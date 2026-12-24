"""Where each evidence item of a playbook lives in the source records.

A checklist says what a kind of case needs, not what one case is missing. Declaring the source field of every item
lets code answer the second question, also for identifiers whose value an agent is never given. An empty tuple
means no single source field answers the item: a document to obtain, or something to judge.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

# item -> ((collection, field), ...). Every playbook and partner item must appear here.
EVIDENCE_FIELDS: dict[str, tuple[tuple[str, str], ...]] = {
    'tracking_no': (('cod_shipments', 'tracking_no'),),
    'expected_remit_date': (('cod_shipments', 'expected_remit_date'),),
    'collection_status': (('payments', 'status'),),
    'settlement_id': (('settlements', 'settlement_id'), ('settlement_lines', 'settlement_id')),
    'provider_txn_id': (('payments', 'provider_txn_id'), ('settlement_lines', 'provider_txn_id')),
    'provider_order_ref': (('payments', 'provider_order_ref'),),
    'channel_order_ref': (('sales_orders', 'channel_order_ref'), ('settlement_lines', 'channel_order_ref')),
    'order_id': (('sales_orders', 'order_id'),),
    'bank_reference': (('settlements', 'bank_reference'),),
    'delivered_at': (('sales_orders', 'delivered_at'), ('cod_shipments', 'delivered_at')),
    'promised_at': (('sales_orders', 'promise_deliver_by'),),
    'payment_status': (('payments', 'status'),),
    'refund_status': (('refunds', 'status'),),
    'order_record': (('sales_orders', 'order_id'),),
    'payment_record': (('payments', 'payment_id'),),
    'refund_record': (('refunds', 'refund_id'),),
    'ledger_entries': (('gl_journal', 'journal_id'), ('ar_subledger', 'order_id')),
    'receipt_amount': (('bank_statement', 'amount_vnd'),),
    'receipt_timestamp': (('bank_statement', 'booking_date'),),
    'order_shipping': (('sales_orders', 'shipping_customer_vnd'),),
    'settlement_line': (('settlement_lines', 'line_id'),),
    'cash_count': (('cash_drawer_daily', 'counted_cash_vnd'),),
    'proof_of_delivery': (),
    'expected_payout_date': (),
    'hold_reason': (),
    'acquirer_notice': (),
    'reason_code': (),
    'invoice': (),
    'penalty_line': (),
    'effective_contract': (),
    'actual_fee': (),
    'fee_difference': (),
    'settlement_fee': (),
    'payout_debit': (),
    'subsidy_line': (),
    'commission_line': (),
    'withholding_line': (),
    'candidate_orders': (),
    'remaining_balance': (),
    'pos_log': (),
    'provider_status': (),
    'report_of_shortfall': (),
}


def on_file(records: Mapping[str, object], orders: set[str], cited: set[str],
            items: Iterable[str]) -> dict[str, list[str]]:
    """The items the case's own records already answer, with the refs that do. Never the values.

    A record is the case's own when it is cited by the findings or trace, or belongs to one of its orders. An item
    counts only when every own record of a collection carries the field, so a half-filled case is still asked about.
    """
    own: dict[str, list[tuple[str, object]]] = {}
    for ref, row in sorted(records.items()):
        order = row.get('order_id') or (row.key if row.collection == 'sales_orders' else None)
        if ref in cited or order in orders:
            own.setdefault(row.collection, []).append((ref, row))
    held = {}
    for item in items:
        refs = [ref for collection, field in EVIDENCE_FIELDS.get(item, ())
                if (rows := own.get(collection)) and all(row.get(field) not in (None, '') for _, row in rows)
                for ref, _ in rows]
        if refs:
            held[item] = refs[:6]
    return held
