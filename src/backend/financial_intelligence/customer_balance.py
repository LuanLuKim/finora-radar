"""Customer gross by original charge. Settlement deductions never reduce this ledger."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from backend.data_integration.models import Record

from .context import EvaluationContext
from .matching import CAPTURE_OK, MatchIndex


def capture_parts(captures: list[Record], payable: int):
    """Apply successful charges chronologically to the unpaid portion of one invoice."""
    for pay in captures:
        amount = pay.get("amount_vnd")
        applied = min(payable, amount)
        yield pay, applied, amount - applied
        payable -= applied


UNATTRIBUTED = "refund cannot be attributed to excess on its original charge"


def refunded_last(captures: list[Record], refunds) -> list[Record]:
    """Which charge is the extra one, tried only when taking charges in order leaves a refund without a home.

    A charge returned in full paid for nothing, whoever made it. Identical charges (payer, partner, method, amount) are
    interchangeable. Any other charge keeps its chronological place, so a partial refund never moves between payers.
    """
    def reversed_in_full(p):
        back = sum(row.get("amount_vnd") or 0 for row in refunds.get(p.key, ()) if row.get("status") in ("completed", "pending"))
        return bool(back) and back == p.get("amount_vnd")

    captures = sorted(captures, key=reversed_in_full)
    same = lambda p: (p.get("payer_name"), p.get("provider_code"), p.get("method_code"), p.get("amount_vnd"))
    active = lambda p: any(row.get("status") in ("completed", "pending") for row in refunds.get(p.key, ()))
    slots = defaultdict(list)
    for i, pay in enumerate(captures):
        slots[same(pay) if pay.get("payer_name") else pay.key].append(i)
    out = list(captures)
    for places in slots.values():
        for i, pay in zip(places, sorted((captures[i] for i in places), key=active)):
            out[i] = pay
    return out


@dataclass(frozen=True)
class RefundBalance:
    original_vnd: int = 0
    settled_vnd: int = 0
    pending_vnd: int = 0
    allocations: tuple[dict, ...] = ()
    failed_refund_ids: tuple[str, ...] = ()
    conflict: str | None = None

    @property
    def remaining_vnd(self) -> int:
        return self.original_vnd - self.settled_vnd

    @property
    def max_new_request_vnd(self) -> int:
        return 0 if self.conflict or self.pending_vnd else self.remaining_vnd

    def details(self) -> dict:
        status = "pending" if self.pending_vnd else "settled" if not self.remaining_vnd else "open"
        return dict(status=status, original_vnd=self.original_vnd, settled_vnd=self.settled_vnd, pending_vnd=self.pending_vnd,
                    remaining_vnd=self.remaining_vnd, max_new_request_vnd=self.max_new_request_vnd,
                    refund_allocations=list(self.allocations), failed_refund_ids=list(self.failed_refund_ids))


def customer_balance(ctx: EvaluationContext, ix: MatchIndex, oid: str) -> RefundBalance:
    """Use the same source-level calculation at detection and immediately before signing.

    Replays are already collapsed by the merchant-scoped index. A refund against a
    different charge is never silently applied against another payer's excess.
    """
    order = ix.orders[oid]
    cancelled = order.get("fulfillment_status") in ctx.engine_config.cancelled_statuses
    payable = 0 if cancelled else order.get("customer_payable_vnd")
    captures = [p for p in ix.captures(oid) if p.get("status") in CAPTURE_OK]
    if ix.money_conflicts.get(oid):
        return RefundBalance(conflict="conflicting provider transaction, payment or refund references")
    if type(payable) is not int or payable < 0 or any(
            type(p.get("amount_vnd")) is not int or p.get("amount_vnd") < 0 for p in captures):
        return RefundBalance(conflict="missing or invalid payable or capture amount")
    original = sum(p.get("amount_vnd") for p in captures) - payable
    if original <= 0:
        return RefundBalance()
    if any(not p.get("provider_txn_id") or not p.get("provider_code") or p.key in ix.pay_conflict
           or not (at := p.get("completed_at") or p.get("initiated_at")) or at > ctx.as_of for p in captures):
        return RefundBalance(conflict="unverified identity or date of a successful capture")

    refunds = defaultdict(list)
    for refund in ix.refunds_by_order.get(oid, ()):
        pid = refund.get("payment_id")
        refunds[ix.payment_alias.get(pid, pid)].append(refund)
    first = _allocate_refunds(ctx, ix, captures, payable, original, refunds)
    if first.conflict != UNATTRIBUTED:
        return first
    second = _allocate_refunds(ctx, ix, refunded_last(captures, refunds), payable, original, refunds)
    return first if second.conflict else second


def _allocate_refunds(ctx: EvaluationContext, ix: MatchIndex, captures: list[Record], payable: int, original: int, refunds) -> RefundBalance:
    allocations, failed = [], []
    settled_total = pending_total = 0
    for pay, _, excess in capture_parts(captures, payable):
        settled = pending = 0
        rows = refunds[pay.key]
        for row in rows:
            amount, status = row.get("amount_vnd"), row.get("status")
            if type(amount) is not int or amount <= 0:
                return RefundBalance(conflict="invalid refund amount")
            if status == "completed":
                at = row.get("completed_at")
                if not at or at > ctx.as_of or (row.get("requested_at") and at < row.get("requested_at")):
                    return RefundBalance(conflict="refund completion not established at the evaluation cut")
                settled += amount
            elif status == "pending":
                pending += amount
            elif status == "failed":
                failed.append(row.key)
            elif status != "cancelled":
                return RefundBalance(conflict="unrecognized refund status")
        if settled + pending > excess:
            return RefundBalance(conflict=UNATTRIBUTED)
        # A deduction is corroboration, never another customer payment. A contradictory
        # deduction must be resolved before a new refund can be proposed.
        deductions = [line.get("amount_vnd") for line in ix.lines_by_payment.get(pay.key, ())
                      if line.get("line_type") == "refund"]
        if deductions and (-sum(deductions) != settled or any(n > 0 for n in deductions)):
            return RefundBalance(conflict="settlement refund disagrees with completed provider refunds")
        if excess:
            allocations.append(dict(payment_id=pay.key, provider_code=pay.get("provider_code"),
                                    provider_txn_id=pay.get("provider_txn_id"), captured_vnd=pay.get("amount_vnd"),
                                    original_vnd=excess, settled_vnd=settled, pending_vnd=pending,
                                    remaining_vnd=excess - settled, refund_ids=sorted(row.key for row in rows)))
            settled_total += settled
            pending_total += pending
    return RefundBalance(original, settled_total, pending_total, tuple(allocations), tuple(sorted(failed)))
