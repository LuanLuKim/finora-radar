"""Close prior non-cash obligations using dated, obligation-specific records."""
from datetime import datetime

from .model import FinancialStateRelease


def close_outcomes(ctx, current: FinancialStateRelease, diag) -> list[dict]:
    from backend.contracts.cases import case_refs, cause_status

    before = ctx.previous_release
    if (not current.may_activate or not isinstance(before, FinancialStateRelease) or not before.may_activate
            or before.merchant_id != current.merchant_id):
        return []
    since = datetime.fromisoformat(before.as_of)
    if since >= ctx.as_of:
        return []
    findings = {item.finding_key: item for item in before.findings}
    open_findings = {item.finding_key: item for item in current.findings}
    blocked = {(open_findings[key].scope_id, item.kind) for item in current.obligations
               if item.status == 'open' and item.amount_vnd != 0
               for key in item.finding_keys if key in open_findings}
    cases = {key: case.case_key for case in case_refs(before) for key in case.finding_keys}
    states = {item.order_id: item for item in current.orders}
    events = []
    for obligation in before.obligations:
        if not obligation.amount_vnd or obligation.status != 'open' or len(obligation.finding_keys) != 1:
            continue
        finding_key, = obligation.finding_keys
        finding = findings.get(finding_key)
        if not finding or cause_status(finding, ()) != 'verified' or finding.scope_type != 'order':
            continue
        oid = finding.scope_id
        actual, state = diag.actuals.get(oid), states.get(oid)
        case_key = cases.get(finding_key)
        if not actual or not state or not case_key or (oid, obligation.kind) in blocked:
            continue
        amount = abs(obligation.amount_vnd)
        if obligation.kind == 'refund_customer' and finding.code in {'CANCEL_NOT_REFUNDED', 'DUPLICATE_CAPTURE'}:
            if state.money_state == 'unknown' or state.customer_refund_gross_vnd:
                continue
            bound = {p['payment_id']: p['remaining_vnd'] for p in finding.details.get('refund_allocations', ())
                     if p['remaining_vnd']}
            if not bound:
                # Legacy cancellation releases had exactly one original charge.
                ids = [ref.partition(':')[2] for ref in finding.evidence if ref.startswith('payments:')]
                if len(ids) != 1 or finding.code != 'CANCEL_NOT_REFUNDED':
                    continue
                bound = {ids[0]: amount}
            refs = [row for row in actual.refunds_completed if row.get('payment_id') in bound
                    and (at := row.get('completed_at')) and since < at <= ctx.as_of]
            if not refs or sum(bound.values()) != amount or any(
                    sum(row.get('amount_vnd') for row in refs if row.get('payment_id') == pid) != expected
                    for pid, expected in bound.items()):
                continue
            effective_at = max(row.get('completed_at') for row in refs)
        elif obligation.kind == 'correct_books' and state.books_state == 'consistent' and state.money_state == 'received':
            ledger = actual.ar
            same_receipts = {ref for ref in finding.evidence if ref.startswith('settlement_lines:')}
            actual_receipts = {row.ref.short() for row in actual.received_lines}
            if (not ledger or ledger.ref.short() not in finding.evidence or not same_receipts
                    or same_receipts != actual_receipts or not (effective_at := ledger.get('updated_at'))
                    or not since < effective_at <= ctx.as_of):
                continue
            refs = [ledger, *actual.received_lines]
        else:
            continue
        events.append(dict(event='OutcomeVerified', merchant_id=current.merchant_id, release_id=current.release_id,
                           previous_release_id=before.release_id, case_key=case_key, obligation_ids=[obligation.obligation_id],
                           amount_vnd=amount, remaining_vnd=0, effective_at=effective_at.isoformat(), simulated=False,
                           evidence_refs=sorted(row.ref.short() for row in refs)))
    return events
