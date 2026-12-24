"""Locate divergences along channel routes without reclassifying findings."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from backend.data_integration.models import Record
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.matching import CAPTURE_OK
from backend.financial_intelligence.model import FinancialStateRelease, OrderState, Ref

from .models import TraceStep

_DEDUCTIONS = {'payment_fee', 'commission', 'withholding', 'shipping_fee', 'penalty'}
_COLLECTED = CAPTURE_OK | {'partial'}


def _refs(records: Iterable[Record]) -> list[str]:
    return sorted({f'{record.collection}:{record.key}' for record in records})


def _sum(records: Iterable[Record]) -> int | None:
    amounts = [record.get('amount_vnd') for record in records]
    return sum(amounts) if amounts and None not in amounts else None


def _step(name: str, expected: int | None, actual: int | None, refs: list[str], *,
          pending: bool = False, diverged: bool = False, deduction: int | None = None) -> TraceStep:
    status = ('diverged' if diverged else 'pending' if pending else 'missing' if actual is None else
              'diverged' if expected is not None and expected != actual else 'ok')
    return TraceStep(name, expected, actual, deduction, refs, status)


def _order_steps(state: OrderState, order: Record, payments: list[Record], lines: list[Record],
                 bank_refs: list[str], ledger: Record | None, shipments: list[Record],
                 refunds: list[Record], cash_days: dict) -> list[TraceStep]:
    payable = order.get('customer_payable_vnd')
    expected = state.expected
    net = expected.contractual_net_vnd
    pending = state.money_state == 'in_transit'
    # A partial receipt is evidence of money collected, but does not make the order
    # eligible for a full contractual payout. Keep forecast eligibility with C02.
    collected = [record for record in payments if record.get('status') in _COLLECTED]
    methods = {record.get('method_code') for record in collected or payments}
    method = next(iter(methods)) if len(methods) == 1 else None
    payment = _sum(collected)
    settlement = _sum(lines)
    balance = state.refund_balance
    completed = balance['settled_vnd'] if balance else _sum(row for row in refunds if row.get('status') == 'completed')
    # A confirmed refund debit changes the expected payout, not the original sale.
    if completed and net is not None and _sum(row for row in lines if row.get('line_type') == 'refund') == -completed:
        net -= completed
    deduction = _sum(item for item in lines if item.get('line_type') in _DEDUCTIONS)
    expected_fee = (sum(value for field, value in expected.components.items() if field in _DEDUCTIONS)
                    if expected.components is not None else None)
    steps = [_step('order', payable, payable, _refs([order]))]
    if method == 'COD' or shipments or expected.capture_basis == 'carrier_collected':
        shipment = shipments[0] if len(shipments) == 1 else None
        fee = shipment.get('carrier_fee_vnd') if shipment else None
        actual_fee = deduction if deduction is not None else -fee if fee is not None else None
        steps += [_step('carrier_collection', payable, payment, _refs(payments + shipments),
                        pending=payment is None and any(p.get('status') == 'pending' for p in payments)),
                  _step('carrier_fee', expected_fee, actual_fee, _refs(lines + shipments),
                        pending=pending and actual_fee is None,
                        deduction=-actual_fee if actual_fee is not None else None),
                  _step('carrier_remittance', net, settlement, _refs(lines + shipments),
                        pending=pending and settlement is None,
                        diverged=state.primary_code == 'COD_NOT_REMITTED' and settlement is None)]
    else:
        # The absence of a successful record is not a known zero for pending, held,
        # or unverified payments. A confirmed payment discrepancy is still visible.
        false_success = state.primary_code == 'FALSE_PAYMENT_SUCCESS'
        steps.append(_step('payment', payable, payment, _refs(payments),
                           pending=not collected and any(p.get('status') in {'held', 'pending'} for p in payments),
                           diverged=false_success or state.primary_code == 'PROVIDER_HOLD'))
        if (collected and method in {'ESCROW', 'CARD', 'EWALLET', 'QR_GATEWAY'}) or lines:
            stage = 'platform_settlement' if method == 'ESCROW' else 'settlement'
            steps.append(_step(stage, net, settlement, _refs(lines), pending=pending and settlement is None,
                               diverged=state.primary_code == 'SETTLEMENT_LATE' and settlement is None,
                               deduction=-deduction if deduction is not None else None))
    if method == 'CASH':
        paid_at = {stamp.date() for row in collected
                   if (stamp := row.get('completed_at') or row.get('initiated_at'))}
        drawer = cash_days.get(next(iter(paid_at))) if len(paid_at) == 1 else None
        # A day-level discrepancy is reported only on the order selected by C02.
        if drawer and (drawer.get('expected_cash_vnd') == drawer.get('counted_cash_vnd')
                       or state.primary_code in {'CASH_DRAWER_SHORT', 'ENG_CASH_DRAWER_EXCESS'}):
            steps.append(_step('cash_drawer', drawer.get('expected_cash_vnd'), drawer.get('counted_cash_vnd'),
                               _refs([drawer])))
    else:
        receipt = state.attributed_receipt_vnd
        # Compare the actual bank allocation with the payout to avoid counting a
        # single charge discrepancy at both the partner and bank stages.
        reported = settlement if settlement is not None else net
        steps.append(_step('bank', reported, receipt if bank_refs or state.money_state in {'short', 'realized_loss'} else None,
                           bank_refs, pending=pending and not bank_refs,
                           diverged=not bank_refs and state.money_state == 'short' and receipt == 0))
    if refunds or balance:
        waiting = bool(balance and balance['status'] in {'pending', 'unverified'})
        steps.append(_step('refund', balance['original_vnd'] if balance else None, completed, _refs(refunds),
                           diverged=state.customer_refund_gross_vnd > 0 and not waiting,
                           pending=waiting or (completed is None and bool(refunds))))
    booked_parts = [ledger.get(field) for field in ('bank_booked_vnd', 'cash_booked_vnd')] if ledger else []
    booked = sum(booked_parts) if booked_parts and None not in booked_parts else None
    steps.append(_step('books', None, booked if state.books_state != 'unknown' else None, _refs([ledger]) if ledger else [],
                       pending=state.books_state == 'pending_expected', diverged=state.books_state == 'mismatch'))
    return steps


def trace_orders(ctx: EvaluationContext, release: FinancialStateRelease) -> dict[str, list[TraceStep]]:
    if (ctx.merchant_id != release.merchant_id or
            ctx.snapshot.snapshot_digest != release.input_versions.get('snapshot_digest')):
        raise ValueError('trace context does not match release')
    snap = ctx.snapshot
    records = {Ref(record.collection, record.key): record for name in
               ('sales_orders', 'payments', 'settlement_lines', 'ar_subledger', 'cod_shipments')
               for record in snap.records(name) if record.merchant_id == release.merchant_id}
    linked: dict[Ref, list[Record]] = defaultdict(list)
    banks: dict[Ref, list[str]] = defaultdict(list)
    settlements: dict[str, list[str]] = defaultdict(list)
    ledgers = {record.get('order_id'): record for record in snap.records('ar_subledger')
               if record.merchant_id == release.merchant_id}
    cash_days = {record.get('business_date'): record for record in snap.records('cash_drawer_daily')
                 if record.merchant_id == release.merchant_id}
    shipments: dict[str, list[Record]] = defaultdict(list)
    for record in snap.records('cod_shipments'):
        if record.merchant_id == release.merchant_id:
            shipments[record.get('order_id')].append(record)
    payment_orders = {}
    for link in release.links:
        if link.status == 'confirmed' and link.relation in {'line->order', 'payment->order'} and link.source in records:
            linked[link.target].append(records[link.source])
            if link.relation == 'payment->order':
                payment_orders[link.source.key] = link.target.key
    refunds: dict[str, list[Record]] = defaultdict(list)
    # Only the terminal record retained by M1 contributes to the displayed amount.
    superseded = {link.source.key for link in release.links if link.relation == 'refund->refund'}
    bound_payments = {link.source.key: link.target.key for link in release.links if link.relation == 'refund->payment'}
    for record in snap.records('refunds'):
        if record.merchant_id == release.merchant_id and record.key not in superseded:
            pid = bound_payments.get(record.key, record.get('payment_id'))
            oid = payment_orders.get(pid) or record.get('order_id')
            refunds[oid].append(record)
    for item in release.allocations:
        if item.target and item.layer == 'bank->order':
            banks[item.target].append(str(item.source))
        if item.target and item.layer == 'bank->settlement':
            settlements[item.target.key].append(str(item.source))
    result = {}
    for state in release.orders:
        ref = Ref('sales_orders', state.order_id)
        if ref not in records:
            continue
        payments = [record for record in linked[ref] if record.collection == 'payments']
        lines = [record for record in linked[ref] if record.collection == 'settlement_lines']
        bank_refs = set(banks[ref]).union(*(settlements[line.get('settlement_id')] for line in lines))
        result[state.order_id] = _order_steps(state, records[ref], payments, lines, sorted(bank_refs),
                                              ledgers.get(state.order_id), shipments[state.order_id],
                                              refunds[state.order_id], cash_days)
    return result


def case_trace(ctx: EvaluationContext, release: FinancialStateRelease, case_key: str) -> list[TraceStep]:
    """Return an ordered trace; grouped cases show each member's route."""
    from .cases import case_order_ids, case_refs

    cases = {case.case_key: case for case in case_refs(release)}
    case = cases.get(case_key)
    if case is None:
        return []
    traces = trace_orders(ctx, release)
    if not case_key.startswith(('BOOKS-', 'BATCH-')):
        return traces.get(case_key, [])
    order_ids = case_order_ids(case, release)
    return [step for oid in sorted(order_ids) for step in traces.get(oid, ())]
