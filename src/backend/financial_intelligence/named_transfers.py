"""Transfers whose own text writes out the order codes. The code and the sum must agree, so no wording is interpreted here.

The order of the rules and the separate surplus follow published designs, no code was copied: Oracle Cash Management runs rules with a
reliable reference first and allows an amount tolerance for one-to-one matches only, Hyperswitch Recon (Apache-2.0) closes an entry within
tolerance and books the difference to an account of its own.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

from backend.data_integration.models import Record

from .context import EngineConfig
from .order_codes import CodeReader, Reading

MAX_RIVAL_ORDERS = 3


@dataclass(frozen=True)
class NamedMatch:
    parts: tuple[tuple[Record, Record, int], ...]     # credit, payment, amount
    surplus: tuple[Record, int] | None = None         # what the credit brings above its order


def read_codes(ix, credit: Record) -> Reading:
    """What the bank text says about the orders of this shop."""
    reader = getattr(ix, "_codes", None)
    if reader is None:
        reader, ix._readings = CodeReader(ix.order_by_ref), {}
        ix._codes = reader
    if credit.key not in ix._readings:
        ix._readings[credit.key] = reader.read(credit.get("description"))
    return ix._readings[credit.key]


def named_orders(ix, credit: Record) -> frozenset[str]:
    """Orders of this shop whose full code the bank text writes out."""
    return read_codes(ix, credit).orders


def small_surplus(config: EngineConfig, due: int, extra: int) -> bool:
    """Small enough to wait without an investigation. The tighter of the two limits decides."""
    return extra <= min(config.surplus_note_vnd, due * config.surplus_note_percent // 100)


def _groups(named: dict[str, frozenset[str]]):
    """Credits and orders tied together by the codes, so money for one order is never judged alone."""
    left = dict(named)
    while left:
        key, orders = left.popitem()
        credits, orders = {key}, set(orders)
        while more := {k for k, names in left.items() if names & orders}:
            credits |= more
            for k in more:
                orders |= left.pop(k)
        yield sorted(credits), sorted(orders)


def _paid_elsewhere(credit: Record, named: list[str], waiting: dict[str, Record], fits, same_payer, *, own_only: bool) -> bool:
    """The amount also fits orders the text does not name: those of the sender, or of anybody when ``own_only`` is off."""
    others = [p for oid, p in waiting.items() if oid not in named and fits(credit, p)]
    mine = [p for p in others if same_payer(credit, p)]
    total = credit.get("amount_vnd")
    return any(p.get("amount_vnd") == total for p in (mine if own_only else others)) or any(
        sum(p.get("amount_vnd") for p in group) == total
        for size in range(2, MAX_RIVAL_ORDERS + 1) for group in combinations(mine, size))


def match_named(ix, credits: list[Record], pays: list[Record], config: EngineConfig, same_payer) -> list[NamedMatch]:
    """One credit for one or several orders, or several credits for one order, equal to the dong. A surplus only one-to-one.

    Money short of its orders stays open: a part payment and a wrong amount look the same here.
    """
    from .matching import transfer_gaps
    by_order = defaultdict(list)
    for p in pays:
        if ix.pay_order.get(p.key) and p.get("initiated_at"):
            by_order[ix.pay_order[p.key]].append(p)
    waiting = {oid: rows[0] for oid, rows in by_order.items() if len(rows) == 1
               and (ix.orders[oid].get("fulfillment_status") or "") not in config.cancelled_statuses}

    def fits(b: Record, p: Record) -> bool:
        return "outside_window" not in transfer_gaps(b, p, config.transfer_window_days)

    rows = {b.key: b for b in credits}
    out = []
    read = {b.key: read_codes(ix, b) for b in credits}
    for keys, orders in _groups({k: r.orders | r.hints for k, r in read.items() if r.orders or r.hints}):
        if not all(oid in waiting for oid in orders) or min(len(keys), len(orders)) != 1:
            continue
        money, due = [rows[k] for k in keys], [waiting[oid] for oid in orders]
        if not all(fits(b, p) for b in money for p in due):
            continue
        # Somebody else's order is named while the sender has orders of exactly this amount: a favour or a wrong code.
        if any(not any(same_payer(b, p) for p in due) and _paid_elsewhere(b, orders, waiting, fits, same_payer, own_only=True)
               for b in money):
            continue
        # A bare number is weaker than a code: nobody else may be waiting for this money, unless the sender is the customer.
        hinted = any(read[k].hints for k in keys)
        if hinted and any(not all(same_payer(b, p) for p in due) and _paid_elsewhere(b, orders, waiting, fits, same_payer, own_only=False)
                          for b in money):
            continue
        extra = sum(b.get("amount_vnd") for b in money) - sum(p.get("amount_vnd") for p in due)
        if extra == 0:
            out.append(NamedMatch(tuple((b, p, min(b.get("amount_vnd"), p.get("amount_vnd"))) for b in money for p in due)))
        elif extra > 0 and not hinted and len(money) == len(due) == 1 and not _paid_elsewhere(
                money[0], orders, waiting, fits, same_payer, own_only=False):
            out.append(NamedMatch(((money[0], due[0], due[0].get("amount_vnd")),), (money[0], extra)))
    return sorted(out, key=lambda m: m.parts[0][0].key)
