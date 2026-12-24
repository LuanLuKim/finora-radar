"""Project engine findings into stable merchant-local case references."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection

from backend.financial_intelligence.context import EngineConfig, EvaluationContext
from backend.financial_intelligence.model import Dim, FinancialStateRelease, Finding

from .models import CaseRef, CauseStatus
from .trace import case_trace, trace_orders

BOOKS_CODES = frozenset({
    'FEE_NOT_ACCRUED', 'STALE_FEE_SCHEDULE', 'COMMISSION_NOT_ACCRUED', 'WITHHOLDING_NOT_ACCRUED',
    'PLATFORM_SUBSIDY_MISSING', 'REFUND_NOT_SYNCED', 'ORDER_MAPPING_ERROR', 'TRANSFER_UNMATCHED',
    'ENG_BOOKS_MISMATCH',
})


def contested_refs(release: FinancialStateRelease) -> frozenset[str]:
    """Records with several possible matches. A finding that rests on one of them is not proven (R13).

    Other tasks also list several records, but those records are not rivals for the same match.
    """
    return frozenset(ref for task in release.verification_tasks
                     if task.kind == 'ambiguous_match' and len(task.candidates) > 1
                     for ref in (task.target, *task.candidates))


def cause_status(finding: Finding | None, contested: Collection[str]) -> CauseStatus:
    """Read predicate certainty without treating amount assumptions as causes."""
    if finding is None or finding.code in {'NONE', 'ENG_COVERAGE_UNKNOWN', 'ENG_UNEXPLAINED_RESIDUAL'}:
        return 'unknown'
    refs = {f'sales_orders:{finding.scope_id}', *finding.evidence}
    if (not finding.evidence or not refs.isdisjoint(contested)
            or finding.verification_status not in {'record_backed', 'verified'} or finding.details.get('predicate_assumed') or any(
                assumption.startswith(('predicate:', 'cause:')) for assumption in finding.assumptions)):
        return 'suspected'
    return 'verified'


def case_order_ids(ref: CaseRef, release: FinancialStateRelease) -> list[str]:
    if any(order.order_id == ref.case_key for order in release.orders):
        return [ref.case_key]
    keys = set(ref.finding_keys)
    members = set()
    for item in release.findings:
        if item.finding_key not in keys:
            continue
        if item.scope_type == 'order':
            members.add(item.scope_id)
        elif item.scope_type == 'settlement':
            members.update(item.details.get('order_ids', ()))
    return sorted(members.intersection(order.order_id for order in release.orders))


def case_refs(release: FinancialStateRelease, ctx: EvaluationContext | None = None) -> list[CaseRef]:
    """List exception, watch and evidence-gap cases, including grouped books cases."""
    config = ctx.engine_config if ctx else EngineConfig()
    priorities = {code: index for index, code in enumerate(config.primary_label_priority)}
    findings = {item.finding_key: item for item in release.findings}
    obligations = {item.obligation_id: item for item in release.obligations}
    impacts = {item.impact_key: item for item in release.impact_items}
    contested = contested_refs(release)
    groups: dict[str, list[Finding]] = defaultdict(list)
    orders = {state.order_id: state for state in release.orders}
    traces = trace_orders(ctx, release) if ctx else {}
    for finding in release.findings:
        if finding.scope_type == 'settlement' and finding.is_exception:
            groups[f'BATCH-{finding.scope_id}'].append(finding)
    for state in release.orders:
        matches = [findings[key] for key in state.finding_keys]
        exceptions = [item for item in matches if item.is_exception and item.code not in BOOKS_CODES]
        if exceptions or state.primary_code == 'IN_TRANSIT' or state.money_state == 'unknown':
            groups[state.order_id] = exceptions or [item for item in matches if item.code == state.primary_code]
        for item in matches:
            if item.code in BOOKS_CODES:
                groups[f'BOOKS-{item.code}'].append(item)

    result = []
    for key, matches in sorted(groups.items()):
        ranked = sorted(matches, key=lambda item: (priorities.get(item.code, len(priorities)), item.finding_key))
        primary = ranked[0] if ranked else None
        state = orders.get(key)
        relevant = matches if state is None else [findings[item] for item in state.finding_keys]
        ids = sorted({oid for item in relevant for oid in item.obligation_ids})
        linked = [obligations[oid] for oid in ids]
        customer = any(item.customer_money for item in linked)
        batch = key.startswith('BATCH-')
        books = key.startswith('BOOKS-') or any(item.involves_books for item in linked)
        if batch and len(linked) > 1:
            amount = None  # Distinct reconciliation gaps may offset. Show the signed legs instead.
        elif batch or (key == 'BOOKS-ORDER_MAPPING_ERROR' and linked):
            # Opposite ledger entries can describe a single misallocated receipt.
            amount = sum(abs(item.amount_vnd) for item in linked if item.amount_vnd is not None) if linked else None
        elif state is None:
            amount = sum(abs(impacts[impact].amount_vnd) for item in matches for impact in item.impact_keys
                         if impacts[impact].dimension in {Dim.ACCOUNTING, Dim.ALLOCATION, Dim.UNAPPLIED})
        elif state.money_state == 'in_transit':
            amount = state.transit_vnd
        elif state.customer_refund_gross_vnd:
            amount = state.customer_refund_gross_vnd
        elif primary and primary.code == 'ENG_AMBIGUOUS_MATCH':
            amount = primary.details.get('payable_vnd')  # Still receivable from this order, not a proven loss.
        else:
            amount = abs(state.open_exposure_vnd) if state.open_exposure_vnd is not None else None
        order_ids = [key] if state else sorted({item.scope_id for item in matches})
        step = next((step.step for oid in order_ids for step in traces.get(oid, ()) if step.status == 'diverged'), None)
        group_status = [cause_status(item, contested) for item in (ranked[:1] if state else ranked)]
        status = ('unknown' if not group_status or 'unknown' in group_status else
                  'suspected' if 'suspected' in group_status else 'verified')
        result.append(CaseRef(key, release.merchant_id, release.release_id, sorted(item.finding_key for item in relevant),
                              ids, primary.code if primary else state.primary_code, status,
                              state.money_state if state else ('unknown' if batch else 'books_only'),
                              amount, customer, books, step))
    return result


__all__ = ['BOOKS_CODES', 'case_refs', 'case_trace', 'cause_status', 'contested_refs']
