"""Bind the policy lookup to a released case. Code only: no model, prompt or network call."""
from __future__ import annotations

import os

from backend.common.paths import DEFAULT_DATASET
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.matching import CAPTURE_OK
from backend.financial_intelligence.model import FinancialStateRelease, OrderState
from backend.governance import agreements, policy_sources
from backend.policy_catalog.case_priority import response_deadline
from backend.policy_catalog.partners import load_partner_profiles
from backend.policy_catalog.paths import penalty_hypotheses
from backend.policy_catalog.playbooks import load_playbooks
from backend.policy_catalog.resolver import OrderEvidence, resolve_case

from backend.contracts.released_case import ReleasedCase
from .projections import procedure_rules


def _order(scope: ReleasedCase, state: OrderState, ctx: EvaluationContext) -> OrderEvidence:
    if state.merchant_id != ctx.merchant_id:
        raise PermissionError('order outside merchant scope')
    row = scope.records[f'sales_orders:{state.order_id}']
    linked = [scope.records[str(link.source)] for link in scope.links
              if link.status == 'confirmed' and link.relation == 'payment->order' and link.target.key == state.order_id]
    # C02's primary capture, restricted to confirmed links in this release.
    pay = min(linked, key=lambda p: (p.get('status') not in CAPTURE_OK,
                                     (p.get('completed_at') or p.get('initiated_at')).isoformat(), p.key), default=None)
    refs = {ref for item in scope.findings if item.scope_id == state.order_id for ref in item.evidence}
    lines = [scope.records[ref] for ref in sorted(refs) if ref.startswith('settlement_lines:') and ref in scope.records]
    penalties = tuple(r for r in lines if r.get('line_type') == 'penalty')
    ids = {r.get('settlement_id') for r in penalties or lines}
    statements = tuple(r for r in ctx.snapshot.records('settlements')
                       if r.merchant_id == ctx.merchant_id and r.key in ids)
    expected = state.expected
    fee = -(expected.components['payment_fee']) if expected.components and 'payment_fee' in expected.components else None
    return OrderEvidence(row, pay, expected.contract_id, expected.rail_code, expected.rail_basis,
                         expected.contractual_net_vnd, fee, state.attributed_receipt_vnd, expected.expected_payout_date,
                         expected.due_with_grace, state.recheck_on, penalties, statements)


def resolve_policy(ctx: EvaluationContext, release: FinancialStateRelease, case_key: str, *, amendments=()) -> dict:
    """Terms, fees, deadlines and steps in force at each event of the case.

    Every claim states how its source was found (`lookup`, see `resolver.LOOKUPS`) with reference,
    version and effective dates. The caller authorizes access to the merchant first."""
    if ctx.merchant_id != release.merchant_id or ctx.policy.merchant_id != ctx.merchant_id:
        raise PermissionError('policy outside merchant scope')
    if not release.may_activate:
        raise ValueError('inactive release')
    scope = ReleasedCase(ctx, release, case_key)
    if len(scope.findings) != len(scope.case.finding_keys):
        raise PermissionError('finding outside merchant scope')
    orders = [_order(scope, state, ctx) for state in scope.orders]
    notices = [day for f in scope.findings if f.code == 'PAYOUT_NETTING' and (day := response_deadline((f,))[0])]
    return resolve_case(ctx.policy, ctx.snapshot, scope.case, ctx.as_of_date, orders, scope.codes,
                        amendments=amendments, penalty_notices=notices)


def recovery_procedures(ctx: EvaluationContext, codes, dataset=None):
    """Return only reference procedures and partner descriptors for this merchant."""
    root = dataset or os.environ.get('FINORA_DATASET') or DEFAULT_DATASET
    try:
        playbooks = load_playbooks(root)
    except FileNotFoundError:
        playbooks = {}
    try:
        partners = load_partner_profiles(root)
    except FileNotFoundError:
        partners = {}
    keys = {(t.provider_code, t.method_code) for t in ctx.policy.contracts if t.merchant_id == ctx.merchant_id}
    fields = ('steps', 'evidence_checklist', 'preconditions', 'sources', 'action_codes', 'responsible_party')
    return dict(**procedure_rules(codes), playbooks={code: {f: playbooks[code][f] for f in fields} for code in codes if code in playbooks},
                partners=[dict(provider=p.provider_code, method=p.partner_type, required_ids=p.required_ids,
                               source=p.source, channel=p.contact_channel)
                          for key, p in partners.items() if key in keys])


def _bound_policy(store, ctx, release, case_key):
    if ctx.merchant_id != release.merchant_id or ctx.policy.merchant_id != ctx.merchant_id:
        raise PermissionError('policy outside merchant scope')
    rows = agreements.records(store, ctx.merchant_id)
    answer = resolve_policy(ctx, release, case_key, amendments=rows)
    binding = agreements.binding(answer, rows)
    scope = binding['policy_binding']
    tips = policy_sources.guidance(policy_sources.records(store, ctx.merchant_id), scope) if scope else []
    binding['guidance_stamp'] = policy_sources.fingerprint(tips)
    return answer, rows, binding, tips


def test_hypothesis(store, ctx: EvaluationContext, release: FinancialStateRelease, case_key: str) -> dict:
    """Read-only C03 query. Return expectations and a local version binding, not a finding."""
    answer, _, binding, tips = _bound_policy(store, ctx, release, case_key)
    tests, paths = [], {}
    for path in answer['resolution_paths']:
        if path['code'] == 'PAYOUT_NETTING':
            tests.extend(penalty_hypotheses(path))
        if path['agreement_ids']:
            fields = ('deadline', 'deadline_answer', 'deadline_state', 'agreement_status', 'penalty_basis')
            paths[path['code']] = {k: path[k] for k in fields if k in path}
    return dict(binding=binding, review_paths=paths, hypothesis_tests=tests, guidance=tips)


def query_recovery_policy(store, ctx: EvaluationContext, release: FinancialStateRelease, case_key: str, *, dataset=None):
    """S08 projection for C05. Never return a raw agreement, clause or document text."""
    answer, rows, binding, tips = _bound_policy(store, ctx, release, case_key)
    routes = []
    for path in answer['resolution_paths']:
        active = [r for r in rows if r['agreement_id'] in path['agreement_ids']]
        refs = [f"contract_amendment:{r['agreement_id']}@{r['version']}" for r in active]
        route = dict(code=path['code'], policy_sources=refs)
        if 'decision' in path:
            route['decision'] = path['decision']
        elif active:
            # Legacy procedure metadata for the other families, without source passages.
            route.update({key: path.get(key) for key in ('agreement_status', 'deadline_status', 'deadline_state',
                                                        'deadline_start_missing', 'deadline')})
        blocked_contact = 'verify_conflicting_terms' in path.get('decision', {}).get('preconditions', ())
        if active and path['agreement_status'] != 'conflict' and not blocked_contact:
            requested = list(path.get('agreement_evidence', ()))
            if path.get('deadline_start_missing'):
                requested.append(path['deadline_missing'])
            if path.get('penalty_basis') == 'handover':
                requested.extend(path.get('right_missing', ()))
            contacts = {r['contact'] for r in active if r.get('contact')}
            route['local_routing'] = dict(checklist=requested, deadline=path['deadline'],
                                          channel=next(iter(contacts)) if len(contacts) == 1 else None)
        advisory_contacts = set()
        for tip in tips:
            if tip['code'] not in ('GENERAL', path['code']):
                continue
            route.setdefault('advisory_evidence', []).extend(tip['evidence'])
            route.setdefault('advisory_refs', []).append(tip['ref'])
            if tip.get('contact'):
                advisory_contacts.add(tip['contact'])
        if len(advisory_contacts) == 1 and not active and not blocked_contact:
            # Display as a suggested point of contact, never as a sending address.
            route['advisory_contact'] = next(iter(advisory_contacts))
        routes.append(route)
    # Only generated fee/SLA descriptions from the pinned reference tables. Private
    # clauses remain in Z9 and are resolved by exact version for local readers.
    catalog = {}
    for claim in answer['claims']:
        if claim['topic'] not in ('fee', 'settlement'):
            continue
        for source in claim['sources']:
            if source['document'] in ('reference/merchant_provider_contracts.csv', 'reference/sla_policies.csv'):
                catalog[(source['document'], source['reference'], source['version'])] = source
    return dict(binding=binding, resolution_paths=routes, catalog_basis=list(catalog.values()),
                procedures=recovery_procedures(ctx, [route['code'] for route in routes], dataset))


def affected_cases(ctx, release, contract, code, terms):
    """Resolve the same contract and transaction time as the rule engine, including COD order time."""
    scope = {f.scope_id for f in release.findings if f.code == code and f.merchant_id == ctx.merchant_id}
    keys = []
    for order in release.orders:
        if order.order_id not in scope or order.expected.contract_id != contract['contract_id']:
            continue
        try:
            answer = resolve_policy(ctx, release, order.order_id)
        except KeyError:
            continue
        if (len(answer['contracts']) == 1 and answer['contracts'][0]['contract_id'] == contract['contract_id']
                and code in {p['code'] for p in answer['resolution_paths']}
                and terms['effective_from'] <= answer['contracts'][0]['transaction_date']
                <= (terms['effective_to'] or '9999-12-31')):
            keys.append(order.order_id)
    return sorted(keys)
