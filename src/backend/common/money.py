"""Integer VND arithmetic.

All money in Finora is an ``int`` number of VND. ``None`` means *unknown*, never zero.
Rounding rule for basis-point fees comes from the sandbox reconciliation rules:
``fee = (amount * bps + 5000) // 10000`` (round half up, amounts are non-negative).
"""
from __future__ import annotations


def bps_fee(amount: int, bps: int) -> int:
    """Round-half-up fee for ``bps`` basis points of ``amount`` VND."""
    if amount < 0 or bps < 0:
        raise ValueError(f"bps_fee expects non-negative inputs, got amount={amount} bps={bps}")
    return (amount * bps + 5000) // 10000


FEE_ASSUMPTION = ('Giả định chờ kế toán duyệt. Làm tròn nửa lên phần trăm phí, áp mức tối thiểu '
                  'và tối đa, sau đó cộng phí cố định.')


def processing_fee(amount_vnd: int, percent_bps: int, fixed_vnd: int = 0,
                   min_vnd: int | None = None, max_vnd: int | None = None) -> int:
    """Pending accountant approval: cap only the rounded percentage, then add the fixed fee."""
    amounts = [amount_vnd, percent_bps, fixed_vnd, *(v for v in (min_vnd, max_vnd) if v is not None)]
    if any(type(v) is not int or v < 0 for v in amounts):
        raise ValueError("fees require non-negative integers")
    if min_vnd is not None and max_vnd is not None and min_vnd > max_vnd:
        raise ValueError("minimum fee exceeds maximum")
    variable = bps_fee(amount_vnd, percent_bps)
    if min_vnd is not None:
        variable = max(variable, min_vnd)
    if max_vnd is not None:
        variable = min(variable, max_vnd)
    return variable + fixed_vnd


def opt_sum(values) -> int | None:
    """Sum that propagates unknowns: any ``None`` makes the total unknown."""
    total = 0
    for v in values:
        if v is None:
            return None
        total += v
    return total
