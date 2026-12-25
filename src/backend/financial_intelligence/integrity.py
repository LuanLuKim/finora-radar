"""Financial Integrity Gate (C02 §4, plan §4). A failure blocks publication."""
from __future__ import annotations

from collections import Counter, defaultdict

from backend.data_integration.models import NormalizedDataSnapshot

from .diagnosis import Diagnosis
from .matching import MatchIndex
from .model import Dim

_EXTERNAL_PREFIXES = ("contracts:",)     # policy references, not snapshot records


def check_integrity(snapshot: NormalizedDataSnapshot, ix: MatchIndex, diag: Diagnosis) -> list[str]:
    v: list[str] = []
    mid = snapshot.merchant_id

    # completeness: one OrderState per order, one class per bank line
    order_ids = Counter(s.order_id for s in diag.orders)
    snap_orders = {o.key for o in snapshot.records("sales_orders") if o.merchant_id == mid}
    if set(order_ids) != snap_orders or any(n != 1 for n in order_ids.values()):
        v.append(f"order completeness: {len(order_ids)} states for {len(snap_orders)} orders")
    snap_bank = {b.key for b in snapshot.records("bank_statement") if b.merchant_id == mid}
    if set(ix.bank_class) != snap_bank:
        v.append(f"bank completeness: {len(ix.bank_class)} classes for {len(snap_bank)} lines")

    # conservation per layer: every bank line and every settlement line allocated exactly once, amounts preserved
    alloc_src = Counter(str(a.source) for a in ix.allocations if a.layer.startswith("bank->"))
    if set(alloc_src) != {f"bank_statement:{k}" for k in snap_bank} or any(
            n != 1 and src.partition(":")[2] not in ix.bank_split for src, n in alloc_src.items()):
        v.append("bank allocation is not a partition of the statement")
    if sum(a.amount_vnd for a in ix.allocations if a.layer.startswith("bank->")) != \
            sum(b.get("amount_vnd") for b in ix.bank_lines.values()):
        v.append("bank allocation amounts not conserved")
    lines = [l for l in snapshot.records("settlement_lines") if l.merchant_id == mid]
    line_alloc = [a for a in ix.allocations if a.layer in ("settlement->order", "settlement->period")]
    if len(line_alloc) != len(lines) or sum(a.amount_vnd for a in line_alloc) != sum(l.get("amount_vnd") for l in lines):
        v.append("settlement line allocation not conserved")
    # Global totals alone allow equal and opposite errors on two different sources.
    expected = Counter((row.collection, row.key, row.get("amount_vnd")) for row in (*ix.bank_lines.values(), *lines))
    shared = defaultdict(list)
    for a in ix.allocations:
        if a.source.collection == "bank_statement" and a.source.key in ix.bank_split:
            shared[a.source.key].append(a)
    for key, parts in shared.items():
        # A shared credit has one row per order it pays, all of them real money, and at most one unapplied rest.
        if any(a.amount_vnd <= 0 for a in parts) or len({str(a.target) for a in parts}) != len(parts):
            v.append(f"bank_statement:{key} is split in an invalid way")
    actual = Counter((a.source.collection, a.source.key, a.amount_vnd) for a in ix.allocations
                     if not (a.source.collection == "bank_statement" and a.source.key in shared))
    actual.update(("bank_statement", key, sum(a.amount_vnd for a in parts)) for key, parts in shared.items())
    if actual != expected:
        v.append("allocation ledger differs from signed source records")

    for item in diag.obligations:
        if item.kind != "refund_customer":
            continue
        balances = (item.original_vnd, item.settled_vnd, item.pending_vnd, item.amount_vnd, item.max_new_request_vnd)
        if (any(type(n) is not int or n < 0 for n in balances)
                or item.original_vnd - item.settled_vnd != item.amount_vnd
                or item.pending_vnd > item.amount_vnd
                or item.max_new_request_vnd > item.amount_vnd
                or (item.pending_vnd and item.max_new_request_vnd)):
            v.append(f"invalid customer refund balance {item.obligation_id}")

    # tenant isolation: every evidence ref resolves to a record of this merchant
    known = {f"{coll}:{r.key}" for coll, recs in snapshot.collections.items() for r in recs
             if r.merchant_id in (mid, None)}
    for f in diag.findings:
        if f.merchant_id != mid:
            v.append(f"finding {f.finding_key} has foreign merchant")
        for e in f.evidence:
            if e not in known and not e.startswith(_EXTERNAL_PREFIXES):
                v.append(f"finding {f.finding_key} cites unknown/foreign ref {e}")
                break

    # unique impact keys; exposure consistent with impacts; null-not-zero under missing capability
    keys = Counter(i.impact_key for i in diag.impacts)
    dup = [k for k, n in keys.items() if n > 1]
    if dup:
        v.append(f"duplicate impact keys: {dup[:3]}")
    imp_by_f: dict[str, list] = defaultdict(list)
    for i in diag.impacts:
        imp_by_f[i.impact_key.rsplit(":", 2)[0]].append(i)
    fin = {f.finding_key: f for f in diag.findings}
    for s in diag.orders:
        if s.money_state == "unknown":
            if s.open_exposure_vnd is not None:
                v.append(f"order {s.order_id}: unknown money state with numeric exposure")
            continue
        if s.open_exposure_vnd is None:
            v.append(f"order {s.order_id}: exposure null without coverage reason")
            continue
        total = 0
        for k in s.finding_keys:
            f = fin[k]
            if not f.is_exception:
                continue
            for i in imp_by_f.get(k, ()):
                if i.dimension is Dim.SHORTFALL:
                    total += i.amount_vnd or 0
                elif i.dimension is Dim.EXCESS:
                    total -= i.amount_vnd or 0
        if total != s.open_exposure_vnd:
            v.append(f"order {s.order_id}: exposure {s.open_exposure_vnd} != impact ledger {total}")
    return v
