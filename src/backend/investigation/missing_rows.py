"""Suppose the row another source quotes is real, reconcile the shop again and say what this order would then be.

A trial on a copy, like recheck.py: never released, stored or booked. Only a payment can be supposed this way, because the payout line gives its
amount, partner and order. A missing bank line cannot: what really arrived is exactly the open question.
"""
from __future__ import annotations

from dataclasses import replace

from backend.data_integration.models import Record
from backend.financial_intelligence.context import assess_capabilities
from backend.financial_intelligence.diagnosis import diagnose
from backend.financial_intelligence.integrity import check_integrity
from backend.financial_intelligence.matching import CAPTURE_OK, build_index

MISSING_VERSION = 'missing-rows-v1'


def suppose(scope, order_id: str, rows: list[dict]) -> dict | None:
    """What the order would be with these payments on file. None when the trial cannot be built or does not balance."""
    ctx, index = scope._ctx, scope._index
    order, added = index.orders.get(order_id), []
    for row in rows:
        like = next((p for p in index.payments.values() if p.get('provider_code') == row['provider'] and p.get('status') in CAPTURE_OK), None)
        if row['source'] != 'payments' or like is None or order is None:
            return None
        lines = [index_line for index_line in ctx.snapshot.records('settlement_lines') if index_line.ref.short() in row['witnesses']]
        net, key, at = sum(line.get('amount_vnd') or 0 for line in lines), f"WHATIF-{row['value']}", order.get('order_time')
        fields = {**like.fields, 'payment_id': key, 'order_id': order_id, 'provider_txn_id': row['value'], 'provider_order_ref': order.get('channel_order_ref'),
                  'amount_vnd': row['amount_vnd'], 'net_vnd': net, 'fee_vnd': row['amount_vnd'] - net, 'initiated_at': at, 'completed_at': at,
                  'payer_name': None, 'description': None}
        added.append(Record('payments', key, like.merchant_id, fields, replace(like.ref, collection='payments', key=key)))
    if not added:
        return None
    snapshot = replace(ctx.snapshot, collections={**ctx.snapshot.collections, 'payments': (*ctx.snapshot.records('payments'), *added)})
    again = build_index(snapshot, frozenset(term.provider_code for term in ctx.policy.contracts), ctx.engine_config)
    result = diagnose(replace(ctx, snapshot=snapshot), ctx.policy, again, assess_capabilities(ctx.snapshot, ctx.as_of_date))
    state = next((row for row in result.orders if row.order_id == order_id), None)
    if state is None or check_integrity(snapshot, again, result):
        return None
    keys = {finding.finding_key for finding in result.findings if finding.scope_type == 'order' and finding.scope_id == order_id}
    duties = [dict(kind=item.kind, amount_vnd=item.max_new_request_vnd if item.max_new_request_vnd is not None else item.amount_vnd)
              for item in result.obligations if keys & set(item.finding_keys)]
    return dict(basis='simulation_only', primary_code=state.primary_code, money_state=state.money_state, duties=duties)
