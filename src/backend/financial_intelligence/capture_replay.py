"""Read-only reconstruction of successful customer charges on one released order."""
from datetime import datetime

from backend.contracts.cases import case_refs
from backend.contracts.trace import trace_orders

from .context import EvaluationContext
from .customer_balance import capture_parts, customer_balance
from .matching import CAPTURE_OK, build_index
from .model import FinancialStateRelease


def capture_replay(ctx: EvaluationContext, release: FinancialStateRelease, case_key: str) -> dict | None:
    """Return no sequence when the evidence cannot establish the order of capture."""
    mid = ctx.merchant_id
    if (not release.may_activate or mid != release.merchant_id or mid != ctx.policy.merchant_id
            or ctx.as_of.isoformat() != release.as_of
            or ctx.snapshot.snapshot_digest != release.input_versions.get('snapshot_digest')
            or ctx.policy.policy_id != release.input_versions.get('policy_id')
            or ctx.engine_version != release.input_versions.get('engine_version')):
        raise ValueError('release binding changed')
    states = [o for o in release.orders if o.order_id == case_key and o.merchant_id == mid]
    if len(states) != 1 or states[0].verification != 'record_backed':
        return None
    if not any(c.case_key == case_key and c.cause_status == 'verified' for c in case_refs(release)):
        return None

    ix = build_index(ctx.snapshot, frozenset(c.provider_code for c in ctx.policy.contracts), ctx.engine_config)
    order = ix.orders.get(case_key)
    if (not order or order.get('cancelled_at') or order.get('fulfillment_status') in ctx.engine_config.cancelled_statuses
            or ix.refunds_by_order.get(case_key) or ix.money_conflicts.get(case_key)
            or any(case_key in pair for pair in ix.pay_conflict.values())
            or any(line.get('line_type') == 'refund' for line in ix.lines_by_order.get(case_key, ()))):
        return None
    payable = order.get('customer_payable_vnd')
    if type(payable) is not int or payable <= 0:
        return None

    # MatchIndex collapses duplicate notifications for a provider transaction.
    # An ID can break a sort tie, but cannot prove which charge came first.
    charges = [p for p in ix.captures(case_key) if p.get('status') in CAPTURE_OK]
    if not charges:
        return None
    times, transactions = set(), set()
    for p in charges:
        at, txn, amount = p.get('completed_at'), p.get('provider_txn_id'), p.get('amount_vnd')
        if (not isinstance(at, datetime) or at.utcoffset() is None or at > ctx.as_of or at in times
                or not p.key or not p.get('provider_code') or not isinstance(txn, str) or not txn.strip()
                or txn in transactions or type(amount) is not int or amount <= 0):
            return None
        times.add(at)
        transactions.add(txn)

    frames = []
    applied = excess = 0
    for pay, used, extra in capture_parts(sorted(charges, key=lambda p: p.get('completed_at')), payable):
        applied += used
        excess += extra
        frames.append(dict(at=pay.get('completed_at').isoformat(), payment_id=pay.key,
                           provider_txn_id=pay.get('provider_txn_id'), amount_vnd=used + extra,
                           captured_vnd=applied + excess, excess_vnd=excess,
                           status='excess' if excess else 'matched' if applied == payable else 'partial'))

    balance = customer_balance(ctx, ix, case_key)
    step = next((s for s in trace_orders(ctx, release)[case_key]
                 if s.step in {'payment', 'carrier_collection'}), None)
    if (balance.conflict or not step or step.expected_vnd != payable or step.actual_vnd != applied + excess
            or balance.original_vnd != excess or states[0].customer_refund_gross_vnd != excess
            or states[0].refund_balance != (balance.details() if excess else None)):
        return None
    return dict(simulated=True, merchant_id=mid, case_key=case_key, release_id=release.release_id,
                payable_vnd=payable, frames=frames)
