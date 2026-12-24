"""H4. Try to break a candidate rule before anyone uses it.

Cases are built from the difference between the confirmed condition and the candidate: date edges, partner, rail, repeated
prefixes and collisions. The judge below reads the condition itself and does not call the rule's own normaliser. No
violation inside the budget is not a proof, so the best verdict is a request for human review.
"""
from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date, timedelta
from random import Random

from .change_impact import PAIRED, RefRow, build_index, decide

BLOCKED, REVIEW_REQUIRED, INCONCLUSIVE = 'BLOCKED', 'REVIEW_REQUIRED', 'INCONCLUSIVE'
MAX_CASES, MAX_SECONDS = 100, 1.0
_FIELDS = ('partner_id', 'rail', 'prefix', 'effective_from', 'effective_to')


def compare_rules(approved, candidate) -> list[dict]:
    out = [dict(field=name, approved=_plain(getattr(approved, name)), candidate=_plain(getattr(candidate, name)))
           for name in _FIELDS if getattr(approved, name) != getattr(candidate, name)]
    if candidate.strips != 1:
        out.append(dict(field='strips', approved=1, candidate=candidate.strips))
    if candidate.on_ambiguous != 'hold':
        out.append(dict(field='on_ambiguous', approved='hold', candidate=candidate.on_ambiguous))
    return out


def _plain(value):
    return value.isoformat() if isinstance(value, date) else value


def _expected_code(rule, row: RefRow) -> str:
    """The reading the confirmed condition allows, written out from its text."""
    if row.partner_id != rule.partner_id or row.rail != rule.rail or row.day < rule.effective_from:
        return row.code
    if rule.effective_to is not None and row.day > rule.effective_to:
        return row.code
    head, tail = row.code[:len(rule.prefix)], row.code[len(rule.prefix):]
    return tail if head == rule.prefix and tail else row.code


def check(rows: Iterable[RefRow], approved, candidate) -> dict | None:
    rows = list(rows)
    partner = [r for r in rows if r.side == 'partner']
    for row in partner:
        want, got = _expected_code(approved, row), candidate.normalize(row.code, row.partner_id, row.rail, row.day)
        if want == got:
            continue
        code = ('OUTSIDE_SCOPE_CHANGED' if want == row.code else 'IN_SCOPE_MISSED' if got == row.code
                else 'PREFIX_REMOVED_WRONGLY')
        return dict(code=code, row_id=row.row_id, expected=want, actual=got)
    want = Counter((r.partner_id, r.rail, _expected_code(approved, r)) for r in partner)
    own = Counter((r.partner_id, r.rail, r.code) for r in rows if r.side == 'internal')
    index = build_index(rows)
    for order in sorted(index.by_order):
        row = index.by_order[order]
        key = (row.partner_id, row.rail, row.code)
        if want[key] and (want[key] > 1 or own[key] > 1) and decide(index, order, candidate).status == PAIRED:
            return dict(code='AMBIGUOUS_PAIR_CHOSEN', row_id=row.row_id, expected='hold', actual=PAIRED)
    return None


def generate(approved, candidate, *, seed: int = 44, rails: Iterable[str] = (), partners: Iterable[str] = ()):
    """Yield (family, rows). Families that match the rule difference come first."""
    rng, day = Random(seed), timedelta(days=1)
    rails = [approved.rail, *sorted({*rails, candidate.rail or approved.rail, 'OTHER_RAIL'} - {approved.rail})]
    partners = [approved.partner_id, *sorted({*partners, candidate.partner_id or approved.partner_id, 'OTHER_PARTNER'}
                                             - {approved.partner_id})]
    edges = {approved.effective_from - day, approved.effective_from, approved.effective_from + day}
    for edge in (approved.effective_to, candidate.effective_from, candidate.effective_to):
        if edge:
            edges |= {edge - day if edge > date.min else edge, edge, edge + day if edge < date.max else edge}
    inside = approved.effective_from
    prefixes = list(dict.fromkeys((approved.prefix, candidate.prefix)))
    diff = {item['field'] for item in compare_rules(approved, candidate)}

    def rows(partner, rail, when, codes, shop):
        number = rng.randrange(100_000, 999_999)
        base = str(number)
        amount = 10_000 * rng.randrange(1, 500)
        make = lambda side, i, text: RefRow(f'{side[0].upper()}{i}', side, f'O{i}' if side == 'internal' else None, partner,
                                            rail, text.replace('#', base), amount, when)
        return [make('internal', i, text) for i, text in enumerate(shop)] + [
            make('partner', i, text) for i, text in enumerate(codes)]

    plan = []
    for prefix in prefixes:
        for rail in rails[1:]:
            plan.append(('rail', (partners[0], rail, inside, [prefix + '#'], [prefix + '#'])))
        for partner in partners[1:]:
            plan.append(('partner_id', (partner, rails[0], inside, [prefix + '#'], [prefix + '#'])))
        for when in sorted(edges):
            plan.append(('effective_from', (partners[0], rails[0], when, [prefix + '#'], ['#'])))
        for times in (2, 3):
            plan.append(('strips', (partners[0], rails[0], inside, [prefix * times + '#'], [prefix * (times - 1) + '#'])))
        plan.append(('prefix', (partners[0], rails[0], inside, [prefix + '-#'], ['-#'])))
        plan.append(('on_ambiguous', (partners[0], rails[0], inside, ['#', prefix + '#'], ['#'])))
        plan.append(('on_ambiguous', (partners[0], rails[0], inside, [prefix + '#'], ['#', '#'])))
    alias = {'effective_to': 'effective_from'}
    wanted = {alias.get(name, name) for name in diff}
    plan.sort(key=lambda item: item[0] not in wanted)
    while True:
        for family, spec in plan:
            yield family, rows(*spec)


def shrink(rows: list[RefRow], approved, candidate, code: str) -> list[RefRow]:
    """Drop rows, then shorten the shared reference, while the same violation remains."""
    def still(trial):
        try:
            found = check(trial, approved, candidate)
        except ValueError:
            return False
        return bool(found and found['code'] == code)

    moved = True
    while moved:
        moved = False
        for item in list(rows):
            trial = [row for row in rows if row is not item]
            if trial and still(trial):
                rows, moved = trial, True
    digits = max((''.join(ch for ch in row.code if ch.isdigit()) for row in rows), key=len, default='')
    while len(digits) > 1:
        trial = [replace(row, code=row.code.replace(digits, digits[:-1])) for row in rows]
        if not still(trial):
            break
        rows, digits = trial, digits[:-1]
    return rows


def _pairs(rows, rule) -> dict:
    index = build_index(rows)
    return {order: decide(index, order, rule).as_dict() for order in sorted(index.by_order)}


def probe(approved, candidate, *, seed: int = 44, rails=(), partners=(), max_cases: int = MAX_CASES,
          max_seconds: float = MAX_SECONDS, clock: Callable[[], float] = time.monotonic) -> dict:
    start, tried = clock(), 0
    out = dict(rule_diff=compare_rules(approved, candidate), seed=seed, limits=dict(max_cases=max_cases,
               max_seconds=max_seconds), violation=None, input_rows=[], old_pairs={}, new_pairs={})
    for family, rows in generate(approved, candidate, seed=seed, rails=rails, partners=partners):
        if clock() - start > max_seconds:
            return dict(out, verdict=INCONCLUSIVE, cases=tried, stop_reason='TIME_BUDGET')
        if tried >= max_cases:
            return dict(out, verdict=REVIEW_REQUIRED, cases=tried, stop_reason='CASES_EXHAUSTED')
        tried += 1
        found = check(rows, approved, candidate)
        if found:
            size = len(rows)
            rows = shrink(rows, approved, candidate, found['code'])
            return dict(out, verdict=BLOCKED, cases=tried, stop_reason='COUNTEREXAMPLE', family=family,
                        violation=check(rows, approved, candidate), rows_before_shrinking=size,
                        input_rows=[dict(row_id=r.row_id, side=r.side, partner_id=r.partner_id, rail=r.rail, code=r.code,
                                         amount_vnd=r.amount_vnd, day=r.day.isoformat()) for r in rows],
                        old_pairs=_pairs(rows, approved), new_pairs=_pairs(rows, candidate))


def backtest(rows: Iterable[RefRow], approved, candidate) -> dict:
    """What history alone would say about the candidate."""
    index = build_index(rows)
    different = [oid for oid in sorted(index.by_order) if decide(index, oid, approved) != decide(index, oid, candidate)]
    return dict(orders=len(index.by_order), different_ids=different, passes_history=not different)
