"""Read-only upper bound on a new refund for a single order."""
from .context import EvaluationContext, assess_capabilities
from .customer_balance import customer_balance
from .matching import build_index


def refund_risk(ctx: EvaluationContext, order_ids: list[str], code: str, amount_vnd: int) -> str | None:
    """Veto-only check. Never create a new obligation or calculate a replacement offer."""
    if len(order_ids) != 1 or type(amount_vnd) is not int or amount_vnd <= 0:
        return 'refund_unverified'
    coverage = assess_capabilities(ctx.snapshot, ctx.as_of_date)
    if not all(coverage[k].available for k in ('refund_absence', 'capture_absence')):
        return 'refund_unverified'
    order_id = order_ids[0]
    ix = build_index(ctx.snapshot, frozenset(c.provider_code for c in ctx.policy.contracts), ctx.engine_config)
    if code not in ('DUPLICATE_CAPTURE', 'CANCEL_NOT_REFUNDED') or order_id not in ix.orders:
        return 'refund_unverified'
    cancelled = ix.orders[order_id].get('fulfillment_status') in ctx.engine_config.cancelled_statuses
    if cancelled != (code == 'CANCEL_NOT_REFUNDED'):
        return 'refund_unverified'
    balance = customer_balance(ctx, ix, order_id)
    if balance.conflict or (not cancelled and not balance.original_vnd and len(ix.captures(order_id)) < 2):
        return 'refund_unverified'
    if balance.pending_vnd:
        return 'refund_pending'
    if amount_vnd > balance.max_new_request_vnd:
        return 'refund_already_paid' if balance.settled_vnd else 'refund_over_limit'
    return None
