"""H3. Find every order a rule or source change can reach, including orders that never had a finding.

The index is built once per observation. A selective run then looks up the partner rows inside the old and the new scope,
the shop references they can reach, rows that compete for the same reference, and orders of a corrected batch. When a
row lacks the date or scope that would place it, the run falls back to every order of the merchant and says so.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime

PAIRED, UNPAIRED, AMBIGUOUS, UNKNOWN = 'PAIRED', 'UNPAIRED', 'AMBIGUOUS', 'UNKNOWN'
_MAX_STRIPS = 3


@dataclass(frozen=True)
class RefRow:
    row_id: str
    side: str                       # internal | partner
    order_id: str | None
    partner_id: str | None
    rail: str | None
    code: str
    amount_vnd: int
    day: date | None
    available_at: datetime | None = None
    group_id: str | None = None

    @classmethod
    def from_dict(cls, row: dict) -> RefRow:
        return cls(row['row_id'], row['side'], row.get('order_id'), row.get('partner_id'), row.get('rail'), row['code'],
                   row['amount_vnd'], date.fromisoformat(row['day']) if row.get('day') else None,
                   datetime.fromisoformat(row['available_at']) if row.get('available_at') else None, row.get('group_id'))


@dataclass(frozen=True)
class Decision:
    order_id: str
    status: str
    pair: tuple[str, ...]
    amount_vnd: int | None          # partner amount minus shop amount of a confirmed pair
    basis: str                      # exact | rule | none

    def as_dict(self) -> dict:
        return dict(order_id=self.order_id, status=self.status, pair=list(self.pair), difference_vnd=self.amount_vnd,
                    basis=self.basis)


@dataclass
class Index:
    rows: dict[str, RefRow]
    by_order: dict[str, RefRow]
    internal: dict[tuple, list[RefRow]] = field(default_factory=lambda: defaultdict(list))
    partner: dict[tuple, list[RefRow]] = field(default_factory=lambda: defaultdict(list))
    slots: dict[tuple, tuple[list[date], list[RefRow]]] = field(default_factory=dict)
    groups: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    unplaced: list[RefRow] = field(default_factory=list)
    reads: int = 0


def build_index(rows: Iterable[RefRow], observed_at: datetime | None = None) -> Index:
    """Index the rows known at one moment. A row delivered twice under the same id counts once."""
    known = {}
    for row in rows:
        if observed_at and row.available_at and row.available_at > observed_at:
            continue
        if known.setdefault(row.row_id, row) != row:
            raise ValueError(f'conflicting versions of {row.row_id}')
    index = Index(known, {})
    slots = defaultdict(list)
    for row in sorted(known.values(), key=lambda r: r.row_id):
        if row.side == 'internal':
            if row.order_id in index.by_order:
                raise ValueError(f'two references for {row.order_id}')
            index.by_order[row.order_id] = row
            index.internal[row.partner_id, row.rail, row.code].append(row)
            if row.group_id:
                index.groups[row.group_id].add(row.order_id)
        elif row.partner_id is None or row.rail is None or row.day is None:
            index.unplaced.append(row)
        else:
            index.partner[row.partner_id, row.rail, row.code].append(row)
            slots[row.partner_id, row.rail].append(row)
    for key, found in slots.items():
        found.sort(key=lambda r: (r.day, r.row_id))
        index.slots[key] = ([r.day for r in found], found)
    return index


def _read(rule, row: RefRow) -> str:
    return rule.normalize(row.code, row.partner_id, row.rail, row.day) if rule else row.code


def decide(index: Index, order_id: str, rule=None) -> Decision:
    own = index.by_order.get(order_id)
    if own is None:
        return Decision(order_id, UNKNOWN, (), None, 'none')
    index.reads += 1
    raw = [own.code]
    if rule:
        raw += [rule.prefix * n + own.code for n in range(1, _MAX_STRIPS + 1)]
    found = []
    for code in raw:
        for row in index.partner.get((own.partner_id, own.rail, code), ()):
            index.reads += 1
            if _read(rule, row) == own.code:
                found.append(row)
    if not found:
        doubt = [r for r in index.unplaced if r.code in raw and r.partner_id in (None, own.partner_id)
                 and r.rail in (None, own.rail)]
        return Decision(order_id, UNKNOWN if doubt else UNPAIRED, (), None, 'none')
    rivals = index.internal[own.partner_id, own.rail, own.code]
    found.sort(key=lambda r: r.row_id)
    if (len(found) > 1 or len(rivals) > 1) and getattr(rule, 'on_ambiguous', 'hold') != 'first':
        return Decision(order_id, AMBIGUOUS, tuple(r.row_id for r in found), None, 'none')
    pick = found[0]
    return Decision(order_id, PAIRED, (pick.row_id,), pick.amount_vnd - own.amount_vnd,
                    'exact' if pick.code == own.code else 'rule')


def _in_scope(index: Index, rule) -> list[RefRow]:
    if rule is None:
        return []
    out = []
    for (partner, rail), (days, rows) in index.slots.items():
        if rule.partner_id not in (None, partner) or rule.rail not in (None, rail):
            continue
        low = bisect_left(days, rule.effective_from) if rule.effective_from else 0
        high = bisect_right(days, rule.effective_to) if rule.effective_to else len(rows)
        index.reads += high - low
        out += [row for row in rows[low:high] if row.code.startswith(rule.prefix)]
    return out


def select_affected(before: Index, after: Index, old_rule=None, new_rule=None, *, changed_groups: Iterable[str] = ()) -> dict:
    if before.unplaced or after.unplaced:
        return dict(order_ids=sorted(before.by_order.keys() | after.by_order.keys()), fallback=True,
                    reason='ROW_WITHOUT_SCOPE')
    rows = {row.row_id: row for index in (before, after) for rule in (old_rule, new_rule) for row in _in_scope(index, rule)}
    # A late or withdrawn row changes the answer of a lookup that used to return nothing.
    for row_id in before.rows.keys() ^ after.rows.keys():
        rows[row_id] = before.rows.get(row_id) or after.rows[row_id]
    for row_id in before.rows.keys() & after.rows.keys():
        if before.rows[row_id] != after.rows[row_id]:
            rows[row_id] = after.rows[row_id]
            rows[row_id + '#before'] = before.rows[row_id]
    chosen = set()
    for row in rows.values():
        if row.side == 'internal':
            chosen.add(row.order_id)
        for code in {row.code, _read(old_rule, row), _read(new_rule, row)}:
            for index in (before, after):
                chosen |= {r.order_id for r in index.internal.get((row.partner_id, row.rail, code), ())}
    for group in changed_groups:
        chosen |= before.groups.get(group, set()) | after.groups.get(group, set())
    return dict(order_ids=sorted(chosen), fallback=False, reason=None)


def recompute(before: Index, after: Index, order_ids: Iterable[str], old_rule=None, new_rule=None) -> dict[str, tuple]:
    return {oid: (decide(before, oid, old_rule), decide(after, oid, new_rule)) for oid in sorted(set(order_ids))}


def full_scan(before: Index, after: Index, old_rule=None, new_rule=None) -> dict[str, tuple]:
    return recompute(before, after, before.by_order.keys() | after.by_order.keys(), old_rule, new_rule)


def changed(pairs: dict[str, tuple]) -> list[str]:
    """A new notice version alone changes nothing. The pair, status, amount or the term actually used must differ."""
    return [oid for oid, (old, new) in pairs.items() if old != new]


def run(before: Index, after: Index, old_rule=None, new_rule=None, *, changed_groups=(), verify: bool = False) -> dict:
    before.reads = after.reads = 0
    chosen = select_affected(before, after, old_rule, new_rule, changed_groups=changed_groups)
    pairs = recompute(before, after, chosen['order_ids'], old_rule, new_rule)
    reads = before.reads + (after.reads if after is not before else 0)
    out = dict(touched_ids=chosen['order_ids'], changed_ids=changed(pairs), fallback=chosen['fallback'],
               fallback_reason=chosen['reason'], before={k: v[0].as_dict() for k, v in pairs.items()},
               after={k: v[1].as_dict() for k, v in pairs.items()}, rows_read=reads,
               orders_total=len(before.by_order.keys() | after.by_order.keys()),
               rows_indexed=len(before.rows.keys() | after.rows.keys()))
    if verify:
        before.reads = after.reads = 0
        whole = full_scan(before, after, old_rule, new_rule)
        out['full_scan_equal'] = {k: whole[k] for k in changed(whole)} == {k: pairs[k] for k in out['changed_ids']}
        out['full_scan_rows_read'] = before.reads + (after.reads if after is not before else 0)
    return out
