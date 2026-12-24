"""Merchant-scoped C06 lifecycle commands and projections."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timezone
from functools import cache
from typing import Literal

from backend.agents.pii import looks_personal, mask_narrative, mask_pii
from backend.common.calendar import BusinessCalendar
from backend.contracts import ApprovalRecord, CaseRef, ResolutionProposal
from backend.contracts.cases import BOOKS_CODES, case_order_ids, case_refs
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease
from backend.financial_intelligence.receipt_evidence import batch_credits
from backend.governance import agreements, decision_review, evidence
from backend.governance.approval import DuplicateSigner, check_obligations
from backend.governance.approval import list_approvals, publish_approval, requirement_for, signing, write_approval
from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.governance.lineage import finding_links, proposal_links, signers
from backend.governance.refund import checked_refund
from backend.policy_catalog import SANDBOX_HOLIDAYS
from backend.policy_catalog.case_priority import deadline_at_risk, priority_key, response_deadline
from backend.policy_catalog.parameters import get_parameter
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock
from backend.shared_state.zones import ZoneStore

from .binding import PROPOSAL_KIND, bind_proposal, proposal_guard
from .queries import MONITORING, REFUND, sent_plan
from .handoff import SIMULATION_LABEL, HandoffRecord, handoff_id
from .lifecycle import CASE_KIND, HANDOFF_KIND, InvalidTransition, advance, open_case, repair_transition_audit
from .outcome import classify, recheck_due, verified_outcome
from .progress import attach_progress, binding_digest, group_refs, progress_groups, selected_groups


_SILENT = frozenset({'submitted', 'no_response'})  # Notes of the accountant, not an answer of the partner.


def consume_plan_proposed(store: ZoneStore, merchant_id: str, event: dict) -> None:
    key, proposal_id = event['subject_refs']
    fields = event['attributes']
    with store.transaction(merchant_id):
        current = store.get_entry('Z5', PROPOSAL_KIND, merchant_id, key)
        if not current or current['version'] != fields['version']:
            return
        payload = current['payload']
        if payload['proposal_id'] != proposal_id or payload['release_id'] != fields['release_id']:
            raise VersionConflict('proposal event does not match the committed plan')
        if 'case_ref' not in fields:
            case = store.get('Z6', CASE_KIND, merchant_id, key)
            if case and case['proposal_version'] == current['version']:
                return
            raise VersionConflict('legacy proposal event has no case binding')
        ref = CaseRef.from_dict(fields['case_ref'])
        if (ref.merchant_id, ref.case_key, ref.release_id) != (merchant_id, key, fields['release_id']):
            raise VersionConflict('proposal event does not match the case scope')
        bind_proposal(store, ref, fields['order_ids'], payload, fields['actor'])


def _batch_shortfall(release, ref, findings):
    """A positive bank shortfall is distinct from a discrepancy in the payout detail."""
    if (not ref.case_key.startswith('BATCH-') or ref.primary_code != 'ENG_BATCH_BANK_GAP'
            or len(ref.finding_keys) != 1 or len(ref.obligation_ids) != 1):
        return None
    finding = findings[ref.finding_keys[0]]
    facts = finding.details
    sid = finding.scope_id
    if (not all(type(facts.get(key)) is int for key in ('lines_vnd', 'header_vnd', 'bank_vnd'))
            or facts['lines_vnd'] != facts['header_vnd'] or not 0 < facts['bank_vnd'] < facts['header_vnd']):
        return None
    credits = batch_credits(release, sid)
    lines = {item.source.key: item.amount_vnd for item in release.allocations
             if item.layer.startswith('settlement->') and str(item.source) in finding.evidence}
    if (sum(credits.values()) != facts['bank_vnd'] or not all(type(value) is int for value in lines.values())
            or sum(lines.values()) != facts['header_vnd']):
        return None
    obligation = next(item for item in release.obligations if item.obligation_id == ref.obligation_ids[0])
    return dict(release_id=release.release_id, release_as_of=release.as_of, obligation_ids=ref.obligation_ids,
                obligation_kind='verify_settlement', responsible_party=obligation.counterparty,
                settlement_id=sid, credits=credits, line_amounts=lines, header_vnd=facts['header_vnd'],
                recoverable_vnd=finding.exposure_vnd)


def _cod_continuation(store, release, order_ids, batch):
    """Keep one already-submitted COD case on the desk. Never apportion a pooled payout."""
    if not batch or len(order_ids) != 1:
        return None
    key, = order_ids
    order = next(item for item in release.orders if item.order_id == key)
    if (order.money_state != 'batch_review' or order.attributed_receipt_vnd != sum(batch['credits'].values())
            or order.expected.investigation_net_vnd != batch['header_vnd']):
        return None
    prior = store.get('Z6', CASE_KIND, release.merchant_id, key)
    if (not prior or prior['status'] not in MONITORING or not prior['handoff_id']
            or prior['case_ref']['primary_code'] != 'COD_NOT_REMITTED'):
        return None
    plan = store.get('Z5', PROPOSAL_KIND, release.merchant_id, key, prior['proposal_version'])
    if (plan and plan.get('action_code') == 'claim_cod'
            and plan.get('responsible_party') == batch['responsible_party']
            and plan.get('recoverable_vnd') == batch['header_vnd']):
        return key
    return None


def sync_cases(store: ZoneStore, release: FinancialStateRelease) -> list[dict]:
    """Refresh the financial projection without overwriting the proposal binding."""
    if not release.may_activate:
        return []
    by_key = {item.finding_key: item for item in release.findings}
    rows = []
    current_keys = set()
    balances = {o.order_id: o.refund_balance for o in release.orders if o.refund_balance}
    cut = datetime.fromisoformat(release.as_of)
    calendar = BusinessCalendar(SANDBOX_HOLIDAYS)
    with store.transaction(release.merchant_id):
        refs = case_refs(release)
        active = {item.case_key for item in refs}
        for ref in refs:
            if not (ref.finding_keys or ref.obligation_ids):
                continue
            deadline, tracked = response_deadline(tuple(by_key[key] for key in ref.finding_keys))
            urgent = deadline_at_risk(deadline, cut.date(), calendar, tracked=tracked)
            order_ids = case_order_ids(ref, release)
            batch = _batch_shortfall(release, ref, by_key)
            cod = _cod_continuation(store, release, order_ids, batch)
            if cod and cod not in active:
                ref = replace(ref, case_key=cod, money_state='batch_review')
                batch = None
            current_keys.add(ref.case_key)
            due = deadline.isoformat() if deadline else None
            entry = open_case(store, ref, order_ids, deadline=due, deadline_risk=urgent,
                              lineage=finding_links(by_key[k] for k in ref.finding_keys))
            plan = entry['payload']
            if batch and not plan.get('batch_origin'):
                plan = dict(plan, batch_origin=batch)
                receipt = store.put('Z6', CASE_KIND, release.merchant_id, ref.case_key, plan, 'resolution',
                                    entry['version'])
                entry = {**entry, **receipt, 'payload': plan}
            balance = balances.get(ref.case_key)
            owed = [item.obligation_id for item in release.obligations
                    if item.obligation_id in ref.obligation_ids and item.kind == 'refund_customer']
            if (balance and balance.get('refund_allocations') and ref.customer_money
                    and not plan.get('refund_origin') and not plan.get('proposal_version')):
                # Positive receipts can arrive before anyone drafts a plan. Preserve the charge identity.
                plan = dict(plan, refund_origin=dict(release_id=release.release_id, release_as_of=release.as_of,
                            obligation_kind='refund_customer', obligation_ids=owed,
                            refund_remaining_vnd=balance['remaining_vnd'],
                            refund_allocations=[{k: part[k] for k in ('payment_id', 'original_vnd', 'remaining_vnd')}
                                                for part in balance['refund_allocations']]))
                receipt = store.put('Z6', CASE_KIND, release.merchant_id, ref.case_key, plan, 'resolution',
                                    entry['version'])
                entry = {**entry, **receipt, 'payload': plan}
            if plan.get('proposal_version') and plan['release_id'] == release.release_id and plan.get('deadline'):
                due = min(due or plan['deadline'], plan['deadline'])
                urgent = urgent or plan.get('deadline_risk', False)
            current = dict(case_ref=ref.to_dict(), order_ids=order_ids, deadline=due, deadline_risk=urgent)
            rows.append(_refresh_projection(store, entry, cut, current))
        for entry in store.list('Z6', CASE_KIND, release.merchant_id):
            if entry['key'] not in current_keys:
                _refresh_projection(store, entry, cut, None)
    return rows


def _refresh_projection(store: ZoneStore, entry: dict, cut: datetime, current: dict | None) -> dict:
    state = entry['payload']
    if state.get('financial_as_of') and cut < datetime.fromisoformat(state['financial_as_of']):
        return state
    payload = {**state, 'financial_as_of': cut.isoformat(), 'current_financial': current}
    if payload != state:
        store.put('Z6', CASE_KIND, entry['merchant_id'], entry['key'], payload, 'resolution', entry['version'])
    return payload

def _check_and_close(row: dict) -> bool:
    """Work was handed off and the problem left the books without the evidence that closes a case."""
    return (row['status'] != 'resolved' and row.get('current_financial', True) is None
            and bool(row['handoff_id'] or row.get('prior_handoffs')))


def queue(store: ZoneStore, merchant_id: str, *, include_closed=False) -> list[dict]:
    live = []
    for item in store.list('Z6', CASE_KIND, merchant_id):
        row = item['payload']
        if _check_and_close(row):
            row = dict(row, check_and_close=True, case_ref=dict(row['case_ref'], amount_at_stake_vnd=0))
        elif row['status'] == 'resolved':
            if not include_closed:
                continue
        elif row.get('current_financial', True) is None:
            continue
        live.append({**row, **(row.get('current_financial') or {}), 'binding_release_id': row['release_id']})
    return sorted(live, key=lambda row: priority_key(
        CaseRef.from_dict(row['case_ref']), row['deadline'], row['deadline_risk']))


def reminder_due(store: ZoneStore, row: dict, ctx: EvaluationContext) -> date | None:
    """The day a handed-off case fell due for a reminder, once the partner stayed silent until this cut."""
    if row['status'] not in MONITORING or not row.get('handoff_id'):
        return None
    mid, key = ctx.merchant_id, row['case_ref']['case_key']
    if any(item['payload']['handoff_id'] == row['handoff_id'] and item['payload']['status'] not in _SILENT
           for item in store.history('Z6', 'ProgressRecord', mid, key)):
        return None
    record = store.get('Z6', HANDOFF_KIND, mid, row['handoff_id'])
    sent = datetime.fromisoformat(record['at']).astimezone(ctx.as_of.tzinfo).date()
    due = ctx.policy.calendar.add_business_days(sent, int(get_parameter('partner_reminder_business_days')))
    if row.get('deadline'):  # A contract deadline that comes first decides.
        due = max(sent, min(due, date.fromisoformat(row['deadline'])))
    return due if ctx.as_of_date >= due else None


def _case(store: ZoneStore, merchant_id: str, case_key: str) -> dict:
    entry = store.get_entry('Z6', CASE_KIND, merchant_id, case_key)
    if entry is None:
        raise KeyError('unknown case')
    return entry


def get_case(store: ZoneStore, merchant_id: str, case_key: str, principal: Principal | None = None, *,
             ctx: EvaluationContext | None = None, release: FinancialStateRelease | None = None) -> dict | None:
    if principal is not None:
        require(principal, merchant_id, 'read')
    case = store.get('Z6', CASE_KIND, merchant_id, case_key)
    if case is None:
        return None
    version = case['proposal_version']
    case['proposal'] = store.get('Z5', PROPOSAL_KIND, merchant_id, case_key, version) if version else None
    case['approvals'] = ([item.to_dict() for item in list_approvals(store, merchant_id, principal, case_key, version)]
                         if principal is not None and version else [])
    case['handoff'] = store.get('Z6', HANDOFF_KIND, merchant_id, case['handoff_id']) if case['handoff_id'] else None
    case['progress'] = [entry['payload'] for entry in store.history('Z6', 'ProgressRecord', merchant_id, case_key)]
    if ctx is not None and release is not None:
        attach_progress(ctx, release, case)
    return case


def _active_proposal(store: ZoneStore, case: dict, version: int | None = None) -> ResolutionProposal:
    bound = case['payload']['proposal_version']
    entry = store.get_entry('Z5', PROPOSAL_KIND, case['merchant_id'], case['key'])
    if entry is None or entry['version'] != bound or (version is not None and version != bound):
        raise VersionConflict('proposal version is not active for this case')
    return ResolutionProposal.from_dict(entry['payload'])


def _approval_count(store: ZoneStore, mid: str, principal: Principal, proposal: ResolutionProposal) -> int:
    records = list_approvals(store, mid, principal, proposal.case_key, proposal.version)
    if any(item.decision == 'reject' for item in records):
        return 0
    return len({item.actor for item in records if item.decision == 'approve' and
                item.proposal_id == proposal.proposal_id and item.proposal_version == proposal.version})


def _required(store: ZoneStore, mid: str, proposal: ResolutionProposal) -> int:
    return requirement_for(store, mid, store.get('Z5', PROPOSAL_KIND, mid, proposal.case_key, proposal.version)
                           )['approvers_required']


def apply_disposition(store: ZoneStore, release: FinancialStateRelease, case_key: str) -> None:
    """Open the drafted plan for signing, or close it, to match the review recorded in this transaction."""
    mid = release.merchant_id
    with store.transaction(mid):
        case = store.get_entry('Z6', CASE_KIND, mid, case_key)
        if (not case or case['payload']['status'] not in {'awaiting_confirmation', 'awaiting_approval', 'approved'}
                or case['payload']['release_id'] != release.release_id):
            return
        version, active = case['payload']['proposal_version'], store.get_entry('Z5', PROPOSAL_KIND, mid, case_key)
        if active['version'] != version:
            return  # A newer draft is about to be bound, and binding reads this review itself.
        plan = active['payload']
        if evidence.stale(store, mid, plan):
            _reopen(store, release, case, 'finding_reviewed')
        elif (case['payload']['status'] == 'awaiting_confirmation'
              and evidence.confirmation(store, mid, plan)['state'] == 'confirmed'
              and not agreements.stale(store, mid, plan)):
            check_obligations(mid, plan, release)
            advance(store, case, 'awaiting_approval', 'resolution', guard=proposal_guard(case_key, version))


def _decide(store: ZoneStore, mid: str, principal: Principal, case_key: str, *args, **options) -> ApprovalRecord:
    with signing(store, mid, principal, case_key):
        return _decide_in_transaction(store, mid, principal, case_key, *args, **options)


def _decide_in_transaction(store: ZoneStore, mid: str, principal: Principal, case_key: str, version: int,
                           decision: Literal['approve', 'reject'], note: str, *,
                           release: FinancialStateRelease | None = None,
                           resolve_approver: Callable[[str], Principal] | None = None,
                           refund_verification: dict | None = None) -> ApprovalRecord:
    require(principal, mid, 'approve_1')
    if type(version) is not int or version < 1:
        raise ValueError('valid proposal version required')
    case = _case(store, mid, case_key)
    proposal = _active_proposal(store, case, version)
    if decision == 'approve':
        store.require_active_release(mid, case['payload']['release_id'])
    existing = next((record for record in list_approvals(store, mid, principal, case_key, version)
                     if record.actor == principal.account_id and record.decision == decision
                     and record.note == mask_narrative(note)
                     and record.refund_verification == refund_verification), None)
    if existing is not None:
        if decision == 'approve' and proposal.action_kind == 'refund' and existing.step == 1:
            checked_refund(mid, store.get('Z5', PROPOSAL_KIND, mid, case_key, version), release, refund_verification)
        completed = any(row['subject_refs'] == [case_key, proposal.proposal_id]
                        and row['attributes'].get('proposal_version') == version
                        and row['attributes'].get('step') == existing.step
                        for row in store.outbox(mid, 'ApprovalRecorded'))
        if (completed and case['payload']['status'] == 'awaiting_approval' and decision == 'approve'
                and _approval_count(store, mid, principal, proposal) < _required(store, mid, proposal)):
            raise DuplicateSigner('second approver must be a different person')
        publish_approval(store, mid, principal, case_key, existing)
        if case['payload']['status'] in {'approved', 'rejected'}:
            repair_transition_audit(store, case)
            return existing
    if decision == 'approve' and case['payload']['status'] == 'awaiting_confirmation':
        evidence.require_confirmed(store, mid, store.get('Z5', PROPOSAL_KIND, mid, case_key, version), 'approval')
    if case['payload']['status'] != 'awaiting_approval':
        raise InvalidTransition('case is not awaiting approval')
    record = existing or write_approval(store, mid, principal, case_key, version, decision, note,
                                         resolve_approver=resolve_approver,
                                         release=release, refund_verification=refund_verification)
    enough = _approval_count(store, mid, principal, proposal) >= _required(store, mid, proposal)
    if decision == 'reject' or enough:
        advance(store, case, 'rejected' if decision == 'reject' else 'approved', principal.account_id,
                guard=proposal_guard(case_key, version))
    return record


def approve(store: ZoneStore, merchant_id: str, principal: Principal, case_key: str, version: int,
            note: str = '', *, release: FinancialStateRelease | None = None,
            resolve_approver: Callable[[str], Principal] | None = None,
            refund_verification: dict | None = None) -> ApprovalRecord:
    return _decide(store, merchant_id, principal, case_key, version, 'approve', note, release=release,
                   resolve_approver=resolve_approver,
                   refund_verification=refund_verification)


def reject(store: ZoneStore, merchant_id: str, principal: Principal, case_key: str, version: int,
           note: str = '') -> ApprovalRecord:
    return _decide(store, merchant_id, principal, case_key, version, 'reject', note)


def consume_approval_recorded(store: ZoneStore, mid: str, event: dict) -> None:
    key, proposal_id = event['subject_refs']
    with store.transaction(mid):
        case = store.get_entry('Z6', CASE_KIND, mid, key)
        version = event['attributes']['proposal_version']
        if not case or case['payload']['status'] != 'awaiting_approval' or case['payload']['proposal_version'] != version:
            return
        try:
            proposal = _active_proposal(store, case, version)
        except VersionConflict:
            return
        if proposal.proposal_id != proposal_id:
            return
        approvals = store.get('Z9', 'approvals', mid, f'{version}:{key}') or {}
        records = [record for record in approvals.get('records', ())
                   if record['proposal_id'] == proposal_id and record['proposal_version'] == version]
        matched = next((record for record in records if record['step'] == event['attributes']['step'] and
                        record['decision'] == event['attributes']['decision']), None)
        if matched is None:
            return
        rejected = next((record for record in records if record['decision'] == 'reject'), None)
        if rejected or len({record['actor'] for record in records if record['decision'] == 'approve'}) >= _required(store, mid, proposal):
            advance(store, case, 'rejected' if rejected else 'approved', (rejected or matched)['actor'],
                    guard=proposal_guard(key, version))


def decide_step_two(store: ZoneStore, release: FinancialStateRelease, principal: Principal, key: str,
                    proposal_id: str, version: int, decision: Literal['approve', 'reject'], note: str, *,
                    resolve_approver: Callable[[str], Principal] | None = None) -> ApprovalRecord:
    mid = release.merchant_id
    require(principal, mid, 'approve_2')
    with signing(store, mid, principal, key):
        case = _case(store, mid, key)
        proposal = _active_proposal(store, case, version)
        approvals = list_approvals(store, mid, principal, key, version)
        if (proposal.proposal_id != proposal_id or case['payload']['release_id'] != release.release_id or
                case['payload']['status'] != 'awaiting_approval' or
                _required(store, mid, proposal) != 2 or len(approvals) != 1 or
                approvals[0].decision != 'approve'):
            raise VersionConflict('approval state changed')
        return _decide_in_transaction(store, mid, principal, key, version, decision, note, release=release,
                                      resolve_approver=resolve_approver)


def record_simulated_outcome(store, mid, key, outcome, expected_version):
    with store.transaction(mid):
        entry = _case(store, mid, key)
        if entry['version'] != expected_version:
            raise VersionConflict('case changed during simulation')
        advance(store, entry, 'resolved', 'resolution', changes={
            'outcome': outcome, 'outcome_attribution': outcome['attribution']})
        store.emit('CaseOutcomeRecorded', mid, [key], outcome)


class ApprovalRequired(InvalidTransition):
    def __init__(self, signed, required):
        super().__init__('handoff requires all named approvals')
        self.signed, self.required = signed, required


def handoff(store: ZoneStore, merchant_id: str, principal: Principal, case_key: str,
            release: FinancialStateRelease, *, at: datetime | None = None,
            expected_proposal: tuple[str, int] | None = None,
            resolve_approver: Callable[[str], Principal] | None = None) -> HandoffRecord:
    require(principal, merchant_id, 'handoff')
    if release.merchant_id != merchant_id:
        raise PermissionError('release outside merchant scope')
    with signing(store, merchant_id, principal, case_key):
        case = _case(store, merchant_id, case_key)
        state = case['payload']
        proposal = _active_proposal(store, case)
        # A delayed request must not pick up a replacement that has since been signed.
        # Check before returning any existing receipt, including idempotent retries.
        if (proposal.case_key != case_key or proposal.version != state['proposal_version']
                or (expected_proposal is not None and expected_proposal != (proposal.proposal_id, proposal.version))):
            raise VersionConflict('handoff does not match the active proposal')
        if state['release_id'] != release.release_id or not release.may_activate:
            raise VersionConflict('refresh the proposal against the current release before handoff')
        payload = store.get('Z5', PROPOSAL_KIND, merchant_id, case_key, proposal.version)
        if state['status'] not in MONITORING:
            evidence.require_confirmed(store, merchant_id, payload, 'handoff')
        required = _required(store, merchant_id, proposal)
        signed = _approval_count(store, merchant_id, principal, proposal)
        if state['status'] in {'awaiting_approval', 'approved', *MONITORING} and signed < required:
            raise ApprovalRequired(signed, required)
        if state['status'] not in {'approved', *MONITORING}:
            raise InvalidTransition('handoff requires an approved proposal')
        identity = handoff_id(merchant_id, proposal)
        existing = store.get('Z6', HANDOFF_KIND, merchant_id, identity)
        if existing and state['handoff_id'] == identity:
            repair_transition_audit(store, case)
            _publish_handoff(store, merchant_id, case_key, HandoffRecord.from_dict(existing))
            return HandoffRecord.from_dict(existing)
        if state['status'] != 'approved' or not proposal.draft_package:
            raise InvalidTransition('no approved draft available for handoff')
        approvals = list_approvals(store, merchant_id, principal, case_key, proposal.version)
        if resolve_approver is not None:
            for approval in approvals:
                approver = resolve_approver(approval.actor)
                role = require(approver, merchant_id, f'approve_{approval.step}')
                if approver.account_id != approval.actor or role != approval.role:
                    raise PermissionError('approval assignment has changed; re-propose before handoff')
        # An existing receipt may still need its lifecycle transition replayed.
        if existing is None:
            check_obligations(merchant_id, payload, release)
            store.require_active_release(merchant_id, release.release_id)
            agreements.require_current(store, merchant_id, payload)
        if existing is None and decision_review.blocks(payload):
            raise decision_review.ReviewBlocked('decision review blocks handoff of this proposal version')
        package = mask_pii(proposal.draft_package)
        if existing is None and proposal.action_kind == 'refund':
            package['refund_verification'] = checked_refund(merchant_id, payload, release,
                                                             approvals[0].refund_verification)
        instant = datetime.fromisoformat(existing['at']) if existing else at or datetime.now(timezone.utc)
        if instant.tzinfo is None or instant < datetime.fromisoformat(release.as_of):
            raise ValueError('handoff time must follow the financial cut')
        if proposal.action_kind == 'chargeback_response' and not payload.get('deadline'):
            raise InvalidTransition('chargeback response requires a documented deadline')
        # The expired date is evidence for this inquiry. It still bars the underlying claim.
        late_inquiry = (proposal.action_kind == 'request_data' and proposal.action_code == 'request_evidence'
                        and 'check_late_exception' in proposal.preconditions and proposal.amount_basis == 'none'
                        and proposal.recoverable_vnd == 0 and not proposal.involves_books
                        and not payload['obligation_ids'] and payload['handoff_mode'] == 'do_elsewhere')
        if (payload.get('deadline') and not late_inquiry
                and instant.astimezone(datetime.fromisoformat(release.as_of).tzinfo).date().isoformat()
                > payload['deadline']):
            raise InvalidTransition('the documented response deadline has elapsed')
        mode = 'sent_simulated' if payload['handoff_mode'] == 'send' else 'handed_off'
        record = HandoffRecord(identity, merchant_id, case_key, proposal.proposal_id, proposal.version,
                               payload['scope_key'], principal.account_id, instant.isoformat(), mode,
                               SIMULATION_LABEL, True, package)
        guard = proposal_guard(case_key, proposal.version)
        if existing:
            record = HandoffRecord.from_dict(existing)
            mode = record.mode
        else:
            store.put('Z6', HANDOFF_KIND, merchant_id, identity, record.to_dict(), 'resolution', expected_version=0,
                      active_guard=guard, expected_release_id=release.release_id)
        advance(store, case, mode, principal.account_id, guard=guard, changes={'handoff_id': identity})
        _publish_handoff(store, merchant_id, case_key, record)
        return record

def _publish_handoff(store: ZoneStore, merchant_id: str, case_key: str, record: HandoffRecord) -> None:
    if not any(row['action'] == 'handoff_recorded' and row['detail'].get('handoff_id') == record.handoff_id
               for row in store.audit_trail(merchant_id, case_key)):
        details = proposal_links(store, merchant_id, case_key, record.proposal_version)
        records = signers(store, merchant_id, case_key, record.proposal_version, record.proposal_id)
        details.update(handoff_id=record.handoff_id, simulated=True, signers=records,
                       approver_names=[r['name'] for r in records if r['decision'] == 'approve'])
        store.audit(merchant_id, record.actor, 'handoff_recorded', case_key, details)
    refs = [case_key, record.handoff_id]
    if not any(row['subject_refs'] == refs for row in store.outbox(merchant_id, 'HandoffRecorded')):
        store.emit('HandoffRecorded', merchant_id, refs,
                   {'proposal_version': record.proposal_version, 'mode': record.mode, 'simulated': True})


def report_progress(store: ZoneStore, merchant_id: str, principal: Principal, case_key: str,
                    status: str, note: str = '', *, partner_reference: str | None = None,
                    ctx: EvaluationContext | None = None, release: FinancialStateRelease | None = None,
                    observed: tuple[str, str] | None = None, credit_ref: str | None = None) -> dict:
    if require(principal, merchant_id, 'handoff') != 'accountant':
        raise PermissionError('partner progress requires an accountant')
    if status not in {'submitted', 'partner_acknowledged', 'partner_requested_evidence',
                      'partner_declined', 'partner_reported_paid', 'no_response'}:
        raise ValueError('unknown progress status')
    if partner_reference is not None and (
            not isinstance(partner_reference, str)
            or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{2,63}', partner_reference)
            or not re.search('[0-9]', partner_reference)
            or re.search('[0-9]{9}', partner_reference.replace('-', '').replace('_', ''))
            or looks_personal(partner_reference)):
        raise ValueError('invalid partner reference')
    with store.transaction(merchant_id):
        case = _case(store, merchant_id, case_key)
        state = case['payload']
        if state['status'] not in MONITORING or not state['handoff_id']:
            raise InvalidTransition('progress requires a recorded handoff')
        if observed is not None and (not release or observed != (state['handoff_id'], release.release_id)):
            raise VersionConflict('progress refers to a different handoff or release')
        binding = {}
        if ctx and release:
            plan = store.get('Z5', PROPOSAL_KIND, merchant_id, case_key, state['proposal_version'])
            handoff_record = store.get('Z6', HANDOFF_KIND, merchant_id, state['handoff_id'])
            if (not plan or not handoff_record or handoff_record['case_key'] != case_key
                    or handoff_record['proposal_id'] != plan['proposal_id']
                    or handoff_record['proposal_version'] != state['proposal_version']):
                raise VersionConflict('progress requires the handed-off proposal')
            groups = selected_groups(progress_groups(ctx, release, state, plan), credit_ref)
            binding = dict(observed_release_id=release.release_id, at_report_refs=list(group_refs(groups)))
            if credit_ref is not None:
                if not observed or len(groups) != 1:
                    raise ValueError('credit not allocated to this case')
                binding.update(credit_ref=credit_ref, binding_digest=binding_digest(ctx, groups))
        elif credit_ref is not None:
            raise ValueError('a credit requires current evidence')
        record = dict(status=status, note=mask_narrative(note), actor=principal.account_id,
                      partner_reference=partner_reference,
                      handoff_id=state['handoff_id'], at=datetime.now(timezone.utc).isoformat(), simulated=True,
                      label=SIMULATION_LABEL, proposal_version=state['proposal_version'], **binding)
        store.put('Z6', 'ProgressRecord', merchant_id, case_key, record, 'resolution',
                  active_guard=dict(zone='Z6', kind=CASE_KIND, key=case_key, version=case['version']),
                  expected_release_id=binding.get('observed_release_id'))
        if state['status'] != 'awaiting_response':
            advance(store, case, 'awaiting_response', principal.account_id)
        if status == 'partner_declined' and release:
            entry = _case(store, merchant_id, case_key)
            _, plan = sent_plan(store, merchant_id, case_key, state['handoff_id'])
            if plan['action_kind'] != REFUND:  # A refund only fails on a refund record.
                _reopen(store, release, entry, 'partner_declined', refused_at=record['at'], recheck_on=None)
        store.audit(merchant_id, principal.account_id, 'progress_reported', case_key,
                    {'status': status, 'handoff_id': state['handoff_id'], 'simulated': True,
                     'partner_reference': partner_reference,
                     'proposal_version': state['proposal_version'], **binding})
        return record


def _refund_receipts(entry, ctx, release, proposal):
    """Pending, tracked and failed receipts of a handed-off refund. A failure counts once nothing else can settle."""
    state, key, mid = entry['payload'], entry['key'], entry['merchant_id']
    balance = next((o.refund_balance for o in release.orders if o.order_id == key and o.merchant_id == mid), None)
    if not balance or not balance.get('remaining_vnd'):
        return None
    expected = {r['payment_id']: r['original_vnd'] for r in proposal.get('refund_allocations', ())}
    if not expected or expected != {r['payment_id']: r['original_vnd'] for r in balance['refund_allocations']}:
        return None
    receipts = {rid for part in balance['refund_allocations'] for rid in part['refund_ids']}
    statuses = {r.key: r.get('status') for r in ctx.snapshot.records('refunds')
                if r.merchant_id == mid and r.key in receipts and r.get('order_id') == key}
    pending = sorted(rid for rid, status in statuses.items() if status == 'pending')
    # One handoff may have several receipts whose final results arrive in different imports.
    tracked = set(state.get('tracked_refund_ids', state.get('pending_refund_ids', ())))
    failed = tracked.intersection(balance['failed_refund_ids'])
    if (pending or not all(statuses.get(rid) in ('completed', 'failed') for rid in tracked)
            or balance['max_new_request_vnd'] != balance['remaining_vnd']):
        failed = set()
    return pending, sorted(tracked.union(pending)), sorted(failed)


def _follow_refund(store, entry, ctx, release, proposal):
    """Track the exact pending receipts. Retrying a failed attempt requires a fresh, signed plan."""
    state, key, mid = entry['payload'], entry['key'], entry['merchant_id']
    receipts = _refund_receipts(entry, ctx, release, proposal)
    if not receipts:
        return None
    pending, tracked, failed = receipts
    if failed:
        return _reopen(store, release, entry, 'refund_failed',
                       facts=dict(failed_ids=failed, prior_handoff_id=state['handoff_id']),
                       pending_refund_ids=[], tracked_refund_ids=[], recheck_on=None)
    due = state.get('recheck_on') or ctx.policy.calendar.next_business_day(ctx.as_of_date).isoformat()
    refreshed = dict(state, pending_refund_ids=pending, tracked_refund_ids=tracked,
                     recheck_on=due, follow_up_owner='accountant')
    if refreshed != state:
        store.put('Z6', CASE_KIND, mid, key, refreshed, 'resolution', entry['version'])
    return None


def _unanswered(store: ZoneStore, entry: dict) -> bool:
    """The partner may still act on this handoff, so the same action must not go out twice."""
    mid, key, state = entry['merchant_id'], entry['key'], entry['payload']
    _, plan = sent_plan(store, mid, key, state['handoff_id'])
    if state.get('outcome') or not plan or not plan['obligation_ids']:
        return False
    replies = [row['payload']['status'] for row in store.history('Z6', 'ProgressRecord', mid, key)
               if row['payload']['handoff_id'] == state['handoff_id']]
    # A partner can refuse a claim. A refund only fails on a refund record.
    return plan['action_kind'] == REFUND or replies[-1:] != ['partner_declined']


def _reopen(store: ZoneStore, release: FinancialStateRelease, entry: dict, reason: str, *,
            facts: dict | None = None, **changes) -> dict:
    state = entry['payload']
    if state['handoff_id']:
        # The handoff leaves the active slot so the rest of the case can be planned. Unanswered, it still blocks
        # its own obligations and still counts towards the signature threshold.
        changes.update(handoff_id=None, prior_handoffs=[*state.get('prior_handoffs', []), state['handoff_id']])
        if reason not in {'refund_failed', 'obligation_settled'} and _unanswered(store, entry):
            changes['live_handoffs'] = [*state.get('live_handoffs', []), state['handoff_id']]
    if state.get('outcome'):
        changes.update(outcome=None, outcome_attribution=None,
                       prior_outcomes=[*state.get('prior_outcomes', []), state['outcome']])
    with store.transaction(entry['merchant_id']):
        reopened = advance(store, entry, 'reopened', 'resolution', changes=changes)
        store.emit('CaseReopened', entry['merchant_id'], [entry['key']],
                   {'release_id': release.release_id, 'reason': reason, **(facts or {})})
    return reopened['payload']


def _reversals(release: FinancialStateRelease) -> dict[str, set[str]]:
    """Open obligations from a refund, chargeback or reversed payout, by order or settlement."""
    findings, result = {item.finding_key: item for item in release.findings}, {}
    for item in release.obligations:
        if item.status != 'open' or item.amount_vnd in (None, 0):
            continue
        for finding in (findings[key] for key in item.finding_keys if key in findings):
            if item.kind in {'dispute_debit', 'refund_customer'} or finding.code == 'ENG_PAYOUT_REVERSAL':
                result.setdefault(finding.scope_id, set()).add(item.obligation_id)
    return result


def _next_recheck(release: FinancialStateRelease, ref: CaseRef | None, order_ids: list[str], cut: datetime) -> str | None:
    """Next check of money that is still inside its grace period and has no other open question."""
    if ref is None or ref.money_state != 'in_transit' or ref.primary_code != 'IN_TRANSIT':
        return None
    days = [order.recheck_on for order in release.orders if order.order_id in order_ids and order.recheck_on]
    return min(days).isoformat() if days and min(days) > cut.date() else None


def _reschedule(store: ZoneStore, release: FinancialStateRelease, entry: dict, day: str) -> dict:
    mid, key, state = entry['merchant_id'], entry['key'], entry['payload']
    with store.transaction(mid):
        store.put('Z6', CASE_KIND, mid, key, dict(state, recheck_on=day), 'resolution', entry['version'])
        store.audit(mid, 'resolution', 'recheck_scheduled', key,
                    {'release_id': release.release_id, 'from': state['recheck_on'], 'to': day})
    return dict(state, recheck_on=day)


def _outcome(entry: dict, release: FinancialStateRelease, proposal: dict, verified, handoff_record: dict | None,
             receipt: dict | None) -> dict:
    attribution = classify(verified, handoff_record)
    outcome = dict(case_key=entry['key'], release_id=release.release_id, as_of=release.as_of, attribution=attribution,
                   origin_as_of=proposal['release_as_of'],
                   origin_code=entry['payload']['case_ref']['primary_code'],
                   obligation_ids=proposal['obligation_ids'],
                   amount_vnd=verified.amount_vnd,
                   recovered_vnd=verified.amount_vnd if attribution == 'attributed_recovery'
                   and not verified.simulated and not (handoff_record or {}).get('simulated')
                   and proposal['obligation_kind'] in {'collect_from_partner', 'dispute_debit'} else 0,
                   evidence_refs=list(verified.evidence_refs), simulated=verified.simulated or bool(
                       handoff_record and handoff_record['simulated'] and attribution != 'self_arrived'),
                   effective_at=verified.effective_at.isoformat() if verified.effective_at else None)
    if receipt:
        outcome.update(receipt_id=receipt['receipt_id'], confirmed_by=receipt['actor'],
                       base_release_id=receipt['base_release_id'])
    return outcome


def _follow_live(store: ZoneStore, entry: dict, planned: set[str], ctx: EvaluationContext | None,
                 release: FinancialStateRelease, verify, receipt: dict | None) -> tuple[dict, list[dict]]:
    """Release earlier handoffs of a reopened case once the evidence shows them settled or failed."""
    mid, key, state = entry['merchant_id'], entry['key'], entry['payload']
    live, outcomes, tracked = [], [], state.get('tracked_refund_ids', [])
    for identity in state.get('live_handoffs', ()):
        record, plan = sent_plan(store, mid, key, identity)
        # The active plan covers the same money, so the main check settles it.
        if set(plan['obligation_ids']) != planned and (verified := verify(state, plan)):
            outcomes.append(_outcome(entry, release, plan, verified, record, receipt))
            continue
        receipts = (_refund_receipts(entry, ctx, release, plan)
                    if ctx and plan['obligation_kind'] == 'refund_customer' else None)
        if receipts:
            _, tracked, failed = receipts
            if failed:
                tracked = []
                continue
        live.append(identity)
    changes = dict(state, live_handoffs=live, tracked_refund_ids=tracked)
    if outcomes:
        changes['prior_outcomes'] = [*state.get('prior_outcomes', []), *outcomes]
    if live == state.get('live_handoffs', []) and tracked == state.get('tracked_refund_ids', []):
        return entry, []
    with store.transaction(mid):
        saved = store.put('Z6', CASE_KIND, mid, key, changes, 'resolution', entry['version'])
        for outcome in outcomes[:1]:  # One outcome event per case and release.
            store.emit('CaseOutcomeRecorded', mid, [key], outcome)
    return {**entry, **saved, 'payload': changes}, outcomes


def _remaining(release: FinancialStateRelease, refs: dict[str, CaseRef]) -> Callable[[str], tuple[list[str], bool]]:
    """What still keeps a case open: its unsettled obligations, and money the evidence no longer explains."""
    unsettled = {item.obligation_id for item in release.obligations if item.status == 'open' and item.amount_vnd != 0}
    # Books corrections of an order have their own case.
    books = {oid for item in release.findings if item.code in BOOKS_CODES for oid in item.obligation_ids}
    books.update(item.obligation_id for item in release.obligations if item.kind == 'correct_books')

    def remaining(key: str) -> tuple[list[str], bool]:
        ref = refs.get(key)
        if ref is None:
            return [], False
        ids = unsettled.intersection(ref.obligation_ids)
        return (sorted(ids if key.startswith('BOOKS-') else ids - books),
                ref.money_state == 'unknown' and not key.startswith('BATCH-'))
    return remaining


def evaluate_outcomes(store: ZoneStore, release: FinancialStateRelease, *,
                      ctx: EvaluationContext | None = None, receipt: dict | None = None) -> list[dict]:
    """Close what the engine evidence settles, reopen on a reversal or a due watch, and renew a watch still in grace.

    A plan settles only its own obligations. The case is resolved once none of its obligations is open.
    """
    if not release.may_activate:
        return []
    if ctx is not None and (ctx.merchant_id != release.merchant_id or
                            ctx.snapshot.snapshot_digest != release.input_versions.get('snapshot_digest')):
        raise ValueError('outcome context does not match the release')
    mid, updated = release.merchant_id, []
    cut = datetime.fromisoformat(release.as_of)
    open_obligations = {item.obligation_id for item in release.obligations if item.status == 'open'
                        and item.kind != 'watch' and item.amount_vnd not in (None, 0)}
    pending_refunds = {o.order_id for o in release.orders if (o.refund_balance or {}).get('pending_vnd')}
    reversed_money = _reversals(release)

    @cache
    def current_refs():
        return {ref.case_key: ref for ref in case_refs(release)}

    @cache
    def remaining():
        return _remaining(release, current_refs())

    @cache
    def base_lines(release_id):
        base = store.archived_release(mid, release_id)
        return frozenset(row['statement_line']['key'] for row in base['bank_lines']) if base else None

    def verify(state, plan):
        return verified_outcome(release, state, plan, ctx=ctx, base_lines=base_lines)

    with merchant_lock(mid):
        for entry in store.list('Z6', CASE_KIND, mid):
            state, key = entry['payload'], entry['key']
            version = state['proposal_version']
            # A request for documents may have a zero payable amount. The
            # positive bank reconciliation still belongs to the original batch.
            proposal = state.get('batch_origin') or (store.get('Z5', PROPOSAL_KIND, mid, key, version) if version
                                                      else state.get('refund_origin'))
            if (not proposal or release.release_id == state['release_id'] or
                    cut < datetime.fromisoformat(proposal['release_as_of'])):
                continue
            planned = set(proposal['obligation_ids'])
            if state.get('live_handoffs'):
                entry, settled = _follow_live(store, entry, planned, ctx, release, verify, receipt)
                state = entry['payload']
                if settled:
                    updated.append(state)
                    continue
            reversals = sorted(reversed_money.get(key.removeprefix('BATCH-'), set())
                               - planned.union(state['case_ref']['obligation_ids']))
            if state['status'] == 'resolved':
                closed_at = datetime.fromisoformat(state['outcome']['as_of'])
                if cut < closed_at:
                    continue
                left, unknown = remaining()(key)
                if cut > closed_at and open_obligations & planned:
                    updated.append(_reopen(store, release, entry, 'obligation_reappeared'))
                elif reversals:
                    updated.append(_reopen(store, release, entry, 'reversal', facts={'obligation_ids': reversals}))
                elif others := sorted(set(left) - planned):
                    updated.append(_reopen(store, release, entry, 'obligation_open', facts={'obligation_ids': others}))
                elif unknown:
                    updated.append(_reopen(store, release, entry, 'evidence_unknown'))
                continue
            verified = verify(state, proposal)
            left, unknown = remaining()(key) if verified else ([], False)
            left = sorted({*left, *reversals})
            last = (state.get('prior_outcomes') or [{}])[-1]
            if ((left or unknown) and set(last.get('obligation_ids', ())) == planned
                    and last.get('origin_as_of') == proposal['release_as_of']):
                verified = None  # This plan is already settled. What is left needs its own plan.
            if verified:
                live = state.get('live_handoffs', [])
                # A reopened case keeps its plan. The handoff of that plan is then among the earlier ones.
                identity = state['handoff_id'] or next((row for row in live if set(
                    sent_plan(store, mid, key, row)[1]['obligation_ids']) == planned), None)
                handoff_record = store.get('Z6', HANDOFF_KIND, mid, identity) if identity else None
                outcome = _outcome(entry, release, proposal, verified, handoff_record, receipt)
                changes = dict(recheck_on=None, pending_refund_ids=[], tracked_refund_ids=[])
                if identity in live:
                    changes['live_handoffs'] = [row for row in live if row != identity]
                with store.transaction(mid):
                    if not (left or unknown):
                        updated.append(advance(store, entry, 'resolved', 'resolution', changes={
                            **changes, 'outcome': outcome, 'outcome_attribution': outcome['attribution']})['payload'])
                    else:
                        changes['prior_outcomes'] = [*state.get('prior_outcomes', []), outcome]
                        if state['status'] in {'open', 'reopened'}:
                            store.put('Z6', CASE_KIND, mid, key, {**state, **changes}, 'resolution', entry['version'])
                            updated.append({**state, **changes})
                        else:
                            updated.append(_reopen(store, release, entry, 'obligation_settled',
                                                   facts={'obligation_ids': left}, **changes))
                    store.emit('CaseOutcomeRecorded', mid, [key], outcome)
            elif reversals and state['status'] in MONITORING | {'watching', 'no_action'}:
                receipts = (_refund_receipts(entry, ctx, release, proposal)
                            if ctx and state['handoff_id'] and proposal['obligation_kind'] == 'refund_customer' else None)
                updated.append(_reopen(store, release, entry, 'reversal', facts={'obligation_ids': reversals},
                                       recheck_on=None, pending_refund_ids=[],
                                       tracked_refund_ids=receipts[1] if receipts else []))
            elif (ctx and state['status'] in MONITORING and state.get('handoff_id')
                  and proposal.get('obligation_kind') == 'refund_customer'):
                reopened = _follow_refund(store, entry, ctx, release, proposal)
                if reopened:
                    updated.append(reopened)
            elif recheck_due(state['status'], state['recheck_on'], cut.date()):
                later = _next_recheck(release, current_refs().get(key), state['order_ids'], cut)
                updated.append(_reschedule(store, release, entry, later) if later else
                               _reopen(store, release, entry, 'recheck_due', recheck_on=None))
            elif (state['status'] == 'watching' and key not in pending_refunds
                  and (ref := current_refs().get(key)) and ref.money_state != 'in_transit'):
                updated.append(_reopen(store, release, entry, 'recheck_due', recheck_on=None))
            elif state['status'] in {'proposed', 'awaiting_confirmation', 'awaiting_approval', 'approved'}:
                updated.append(_reopen(store, release, entry, 'proposal_release_changed'))
    return updated
