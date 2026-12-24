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


def opt_sum(values) -> int | None:
    """Sum that propagates unknowns: any ``None`` makes the total unknown."""
    total = 0
    for v in values:
        if v is None:
            return None
        total += v
    return total
