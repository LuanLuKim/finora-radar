"""Build, validate and publish one plan from a current C02 case."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from importlib import import_module
from pathlib import Path

from backend.agents.llm import LLM
from backend.agents.pii import mask_pii, pii_values
from backend.common.canonical import digest, to_plain
from backend.contracts import ResolutionProposal
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease
from backend.financial_intelligence.refund_review import refund_risk
from backend.governance import agreements, decision_review, evidence
from backend.policy_engine.service import query_recovery_policy
from backend.governance.approval import requirement_for
from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.governance.validation import UnsafeRevision, validate_revision
from backend.governance.lineage import finding_links, proposal_links
from backend.policy_engine.projections import priority_rank
from backend.resolution.queries import blocked_scopes, ensure_can_propose
from backend.investigation.human import finding_basis
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock
from backend.shared_state.zones import ZoneStore

from .actions import Disposition, overlaps
from .advisory import source_records
from .agent import relevant_knowledge, select
from .context import bind_context
from .draft import scopes, verification_message
from .policy import options_for
PROPOSAL_KIND = 'proposal'


def get_proposal(store: ZoneStore, merchant_id: str, case_key: str, version: int | None = None
                 ) -> ResolutionProposal | None:
    payload = store.get('Z5', PROPOSAL_KIND, merchant_id, case_key, version)
    return ResolutionProposal.from_dict(payload) if payload is not None else None


def _optional(module: str, name: str, *args):
    try:
        target = import_module(module)
    except ModuleNotFoundError as exc:
        if exc.name and (module == exc.name or module.startswith(exc.name + '.')):
            return None
        raise
    function = getattr(target, name, None)
    return function(*args) if function else None

def _current_report(store, ref):
    report = to_plain(_optional('backend.investigation.api', 'get_report', store, ref.merchant_id, ref.case_key))
    if report and all(report[key] == getattr(ref, key) for key in ('merchant_id', 'case_key', 'release_id')):
        return report
    return None


def _review(ctx, context, payload, report, records, known):
    risk = None
    if payload['action_kind'] == 'refund' and decision_review.mode() != 'off':
        risk = refund_risk(ctx, context.order_ids, context.ref.primary_code, payload['recoverable_vnd'])
    payload['decision_review'] = decision_review.review(payload, case=context.ref.to_dict(), report=report,
                                                        records=records, known=known, refund_risk=risk)
    return ResolutionProposal.from_dict(payload)


def _attach_local_terms(payload, option, context, answer):
    """Attach only the approved routing supplied by S08, after the model has selected."""
    if option.action.kind not in ('claim', 'chargeback_response', 'request_data'):
        return
    linked = {key for item in option.obligations for key in item.finding_keys}
    codes = {f.code for f in context.findings if f.finding_key in linked} or {context.ref.primary_code}
    for path in answer['resolution_paths']:
        if path['code'] not in codes:
            continue
        payload['policy_sources'].extend(path['policy_sources'])
        if path.get('advisory_evidence') or path.get('advisory_contact'):
            payload['policy_sources'].extend(path['advisory_refs'])
            payload.setdefault('public_evidence_checklist', payload['evidence_checklist'])
            items = list(path['advisory_evidence'])
            if path.get('advisory_contact'):
                items.append('Đối chiếu đầu mối với hợp đồng · ' + path['advisory_contact'])
            payload['evidence_checklist'] = list(dict.fromkeys([*payload['evidence_checklist'], *items]))
        if 'decision' in path:
            payload['policy_decision'] = path['decision']
        route = path.get('local_routing')
        if not route:
            continue
        payload.setdefault('public_evidence_checklist', payload['evidence_checklist'])
        payload['evidence_checklist'] = list(dict.fromkeys([*payload['evidence_checklist'], *route['checklist']]))
        if payload.get('draft_package') and route['channel']:
            payload['draft_package'] = dict(payload['draft_package'], channel=route['channel'])
        if payload['deadline'] and payload['deadline'] == route['deadline']:
            payload['deadline_basis'] = 'approved_amendment'
        break


def _review_basis(answer, context, option, knowledge, citations, report):
    """Freeze reference versions only. Never substitute today's memory for a past decision."""
    references = dict.fromkeys(ref for path in answer['resolution_paths']
                               for ref in [*path['policy_sources'], *path.get('advisory_refs', ())])
    notes = {f"{item['item_id']}@{item['version']}": ('cited' if item['item_id'] in citations else 'context')
             for item in knowledge if relevant_knowledge(context, option, item)}
    for ref in (report or {}).get('knowledge_used', ()):
        notes.setdefault(ref, 'investigation')
    return dict(catalog=answer.get('catalog_basis', []), terms=list(references), knowledge=notes)


def _proposal_event_exists(store: ZoneStore, mid: str, case_key: str, proposal: ResolutionProposal) -> bool:
    return any(row['subject_refs'] == [case_key, proposal.proposal_id]
               and row['attributes']['version'] == proposal.version
               for row in store.outbox(mid, 'ResolutionPlanProposed'))

def _publish_proposal(store: ZoneStore, context, proposal: ResolutionProposal, actor: str) -> None:
    mid, key = context.ref.merchant_id, context.ref.case_key
    details = dict(proposal_links(store, mid, key, proposal.version), version=proposal.version,
                   source=proposal.source, approver_names=[])
    if proposal.decision_review:
        details['decision_review'] = {key: proposal.decision_review[key] for key in
                                      ('mode', 'model', 'rubric', 'verdict', 'blocking', 'rule', 'error')}
    if not any(row['action'] == 'proposal_validated' and row['detail'].get('proposal_id') == proposal.proposal_id
               and row['detail'].get('version') == proposal.version
               for row in store.audit_trail(mid, key)):
        store.audit(mid, actor, 'proposal_validated', key, details)
    if not _proposal_event_exists(store, mid, key, proposal):
        store.emit('ResolutionPlanProposed', mid, [key, proposal.proposal_id],
                   {'version': proposal.version, 'release_id': context.ref.release_id, 'source': proposal.source,
                    'case_ref': context.ref.to_dict(), 'order_ids': context.order_ids, 'actor': actor})


def propose(store: ZoneStore, ctx: EvaluationContext, release: FinancialStateRelease, case_key: str,
            llm: LLM | None, as_of: datetime | date, *, principal: Principal | None = None,
            ensure_current: Callable[[], bool] | None = None, dataset: str | Path | None = None,
            option_id: str | None = None) -> ResolutionProposal:
    """Publish a scoped draft; no LLM output can authorize execution."""
    mid = ctx.merchant_id
    if principal is not None:
        require(principal, mid, 'propose')
    context = bind_context(ctx, release, case_key)
    if not (context.ref.finding_keys or context.ref.obligation_ids):
        raise KeyError('no lifecycle case; see the engine order state')
    day = as_of.date() if isinstance(as_of, datetime) else as_of
    if day != context.cut.date():
        raise ValueError('proposal date must match the financial cut')
    actor = principal.account_id if principal else 'recovery'
    with merchant_lock(mid):
        active = get_proposal(store, mid, case_key)
        if active:
            previous = store.get('Z5', PROPOSAL_KIND, mid, case_key, active.version)
            if datetime.fromisoformat(previous['release_as_of']) > context.cut:
                raise VersionConflict('cannot replace a newer financial cut')
            if (previous['release_id'] == release.release_id and not _proposal_event_exists(store, mid, case_key, active)
                    and not evidence.stale(store, mid, previous) and not evidence.unbound(previous)
                    and not agreements.stale(store, mid, previous)):
                if ensure_current is not None and not ensure_current():
                    raise VersionConflict('financial release changed while preparing the proposal')
                if option_id and option_id != previous.get('selected_option_id'):
                    raise VersionConflict('a selected proposal is pending publication')
                _publish_proposal(store, context, active, previous.get('proposed_by', actor))
                return active
        ensure_can_propose(store, context.ref)
        blocked = blocked_scopes(store, mid, case_key)
    answer = query_recovery_policy(store, ctx, release, case_key, dataset=dataset)
    binding = answer['binding']
    binding['human_review'] = evidence.human_review(store, mid, case_key)
    options = options_for(ctx, context, blocked, procedures=answer['procedures'], policy_paths=answer['resolution_paths'],
                          human_review=binding['human_review'])
    selected_options = [item for item in options if option_id is None or item.selection_id(release.release_id) == option_id]
    if not selected_options:
        raise ValueError('selected option is not eligible on this financial release')
    report = _current_report(store, context.ref)
    subject = _optional('backend.knowledge.api', 'case_subject', ctx, release, case_key) or {
        'code': context.ref.primary_code}
    sample_limit = answer['procedures']['similar_case_k']
    knowledge = [item for item in to_plain(_optional('backend.knowledge.api', 'current_knowledge',
                 store, mid, subject, as_of, sample_limit) or []) if item['merchant_id'] == mid and item['status'] == 'active'
                 and item['tier'] in {'verified', 'observed', 'policy'}]
    similar = to_plain(_optional('backend.knowledge.api', 'find_similar_cases',
                       store, mid, context.ref, as_of, sample_limit) or [])
    known = set().union(*(pii_values(record.fields) for records in ctx.snapshot.collections.values()
                         for record in records if record.merchant_id == mid))
    records = source_records(ctx, context)
    option, selected = select(store, context, selected_options, llm, ctx.policy.policy_id, report, knowledge, similar,
                              known, allow_historical_recheck=option_id is None,
                              source_records=records, calendar=ctx.policy.calendar)
    action = option.action
    version = active.version + 1 if active else 1
    rationale = selected.payload['rationale_vi']
    citations = list(dict.fromkeys(selected.payload['knowledge_cited']))
    proposal = ResolutionProposal(
        proposal_id='RPL-' + digest([mid, case_key])[:24], case_key=case_key, version=version,
        action_code=action.code, action_kind=action.kind, recheck_on=option.recheck_on.isoformat()
        if option.recheck_on else None, rationale=mask_pii(rationale, known_values=known),
        knowledge_cited=citations, responsible_party=option.responsible_party,
        evidence_checklist=list(option.checklist), recoverable_vnd=option.amount_vnd,
        amount_basis=action.basis, priority_rank=priority_rank(context.ref, option.deadline_risk),
        preconditions=list(option.preconditions), approval_requirement={}, draft_package=selected.payload['draft_package'],
        source=selected.source, valid_actions=list(dict.fromkeys(selected.payload.get(
            'valid_actions', [item.action.code for item in options]))),
        involves_books=action.involves_books or any(item.involves_books for item in option.obligations))
    scope_subjects, scope_key = scopes(context, option)
    send = any(step.get('kind') == 'send' for step in option.steps)
    payload = {**proposal.to_dict(), **binding, 'family': action.family, 'scope_subjects': scope_subjects, 'scope_key': scope_key,
               'board': selected.payload['board'], 'rejected_vi': selected.payload['rejected_vi'],
               'advisory_sections': selected.payload['advisory_sections'],
               'checklist_additions_vi': selected.payload['checklist_additions_vi'],
               'lineage': finding_links(context.findings, context.trace),
               'finding_basis': finding_basis(ctx, release, context.ref),
               'proposed_by': actor, 'selected_option_id': option.selection_id(release.release_id),
               'scoped_options': [dict(option_id=item.selection_id(release.release_id), action_code=item.action.code,
                                       counterparty=item.responsible_party, amount_vnd=item.amount_vnd,
                                       obligation_ids=[obligation.obligation_id for obligation in item.obligations])
                                  for item in options],
               'obligation_ids': [item.obligation_id for item in option.obligations],
               'obligation_versions': {item.obligation_id: item.version for item in option.obligations},
               'refund_remaining_vnd': sum(item.amount_vnd or 0 for item in option.obligations
                                           if item.kind == 'refund_customer'),
               'refund_allocations': [{k: part[k] for k in ('payment_id', 'original_vnd', 'remaining_vnd')}
                                      for order in context.orders
                                      for part in (order.refund_balance or {}).get('refund_allocations', [])],
               'obligation_kind': option.obligations[0].kind if option.obligations else None,
               'release_id': release.release_id, 'release_as_of': release.as_of, 'policy_id': ctx.policy.policy_id,
               'deadline': option.deadline.isoformat() if option.deadline else None, 'deadline_risk': option.deadline_risk,
               'deadline_basis': ('source' if option.deadline else 'review'
                                  if 'review_deadline_unknown' in option.preconditions else None),
               'steps': list(option.steps), 'evidence_refs': list(option.evidence_refs),
               'policy_sources': list(option.sources), 'workflow_owner': option.workflow_owner,
               'handoff_mode': 'send' if send and action.kind == 'claim' else 'do_elsewhere',
               'prompt_version': selected.prompt_version, 'model': selected.model, 'trace': selected.trace,
               'cache_key': selected.cache_key, 'knowledge_used': citations, 'knowledge_hypotheses': []}
    payload['approval_requirement'] = (dict(approvers_required=0, reason='no_executable_action')
                                       if action.kind in Disposition else requirement_for(store, mid, payload))
    _attach_local_terms(payload, option, context, answer)
    payload['review_basis'] = _review_basis(answer, context, option, knowledge, citations, report)
    proposal = _review(ctx, context, payload, report, records, known)
    with merchant_lock(mid):
        ensure_can_propose(store, context.ref)
        if ensure_current is not None and not ensure_current():
            raise VersionConflict('financial release changed while preparing the proposal')
        if overlaps(action, scope_subjects, blocked_scopes(store, mid, case_key)):
            raise VersionConflict('an overlapping action is already open')
        agreements.require_current(store, mid, payload)
        store.require_active_release(mid, release.release_id)
        with store.transaction(mid):
            store.put('Z5', PROPOSAL_KIND, mid, case_key, payload, 'recovery', expected_version=version - 1)
            _publish_proposal(store, context, proposal, actor)
    return proposal


def revise(store: ZoneStore, ctx: EvaluationContext, release: FinancialStateRelease, case_key: str, version: int,
           message: str, body: str, *, principal: Principal) -> ResolutionProposal:
    """Publish a human edit as a new proposal version; earlier signatures do not carry over."""
    mid = ctx.merchant_id
    require(principal, mid, 'propose')
    if not message.strip() or len(message) > 2000 or len(body) > 8000:
        raise ValueError('message must be 1 to 2000 characters')
    context = bind_context(ctx, release, case_key)
    with merchant_lock(mid):
        active = get_proposal(store, mid, case_key)
        if active is None or active.version != version:
            raise VersionConflict('proposal version is not active')
        previous = store.get('Z5', PROPOSAL_KIND, mid, case_key, version)
        agreements.require_current(store, mid, previous)
        if previous['release_id'] != release.release_id:
            raise VersionConflict('refresh the proposal against the current release before editing')
        if 'verify_penalty' in active.preconditions or verification_message(active.preconditions):
            raise ValueError('Recheck the source evidence before editing this verification request.')
        if not active.draft_package:
            raise ValueError('this proposal has nothing to send')
        validate_revision(message)
        if body.strip() != message.strip():
            raise UnsafeRevision('the financial block is generated by the engine')
        lines = [message.strip(), '', f'Mã hồ sơ: {case_key}', 'Danh sách đơn: ' + ', '.join(context.order_ids)]
        if active.amount_basis != 'none':
            lines.append(f'Số tiền đối chiếu: {active.recoverable_vnd:,} VND ({active.amount_basis}).')
        lines.extend(['Chứng từ: ' + ', '.join(previous['evidence_refs']), 'Bản nháp, chưa gửi.'])
        body = '\n'.join(lines)
        ensure_can_propose(store, context.ref)
        known = set().union(*(pii_values(record.fields) for records in ctx.snapshot.collections.values()
                             for record in records if record.merchant_id == mid))
        draft = {**active.draft_package, **mask_pii(dict(message=message.strip(), body=body), known_values=known)}
        payload = {**previous, 'lineage': finding_links(context.findings, context.trace),
                   'finding_basis': finding_basis(ctx, release, context.ref),
                   'version': version + 1, 'draft_package': draft, 'revised_by': principal.account_id}
    # External review must not hold the merchant lock. CAS below rejects any concurrent edit.
    proposal = _review(ctx, context, payload, _current_report(store, context.ref), source_records(ctx, context), known)
    with merchant_lock(mid):
        ensure_can_propose(store, context.ref)
        agreements.require_current(store, mid, payload)
        store.require_active_release(mid, release.release_id)
        with store.transaction(mid):
            store.put('Z5', PROPOSAL_KIND, mid, case_key, payload, 'recovery', expected_version=version)
            _publish_proposal(store, context, proposal, principal.account_id)
    return proposal
