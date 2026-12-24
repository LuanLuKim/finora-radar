"""H2. Decide which permitted document to read next, by how many open explanations it separates per unit of cost.

This is a heuristic over simulated cost units. It never reads a document itself and never invents an outcome.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from itertools import combinations

DEFAULT_STEPS = 3


@dataclass(frozen=True)
class Document:
    evidence_id: str
    source_id: str
    cost_units: int
    separates: dict                 # hypothesis -> what the document would show
    mandatory: bool = False
    permitted: bool = True
    title: str = ''


def separated(hypotheses: Collection[str], document: Document) -> int:
    """Pairs of open explanations this document would tell apart. An unknown outcome separates nothing."""
    shows = document.separates
    return sum(a in shows and b in shows and shows[a] != shows[b] for a, b in combinations(sorted(hypotheses), 2))


def narrow(hypotheses: Collection[str], document: Document, outcome: str | None) -> list[str]:
    if outcome is None:
        return sorted(hypotheses)
    return sorted(h for h in hypotheses if document.separates.get(h, outcome) == outcome)


def rank_next(hypotheses: Collection[str], available: Iterable[Document], seen: Collection[str], budget: int) -> dict:
    """``seen`` holds evidence ids already read, prefetched documents included."""
    documents = list(available)
    allowed = {d.evidence_id: d for d in documents if d.permitted}
    seen = set(seen)
    read_sources = {allowed[e].source_id for e in seen if e in allowed}
    missing = sorted(d.evidence_id for d in allowed.values() if d.mandatory and d.source_id not in read_sources)
    options, sources = [], {}
    for doc in sorted(allowed.values(), key=lambda d: (d.cost_units, d.evidence_id)):
        if doc.evidence_id in seen or doc.source_id in read_sources or doc.source_id in sources:
            continue                                    # a copy of a source already read or already offered
        sources[doc.source_id] = doc
        pairs = separated(hypotheses, doc)
        if pairs or doc.mandatory:
            options.append((not doc.mandatory, -pairs / max(1, doc.cost_units), doc.cost_units, doc.evidence_id, pairs, doc))
    options.sort(key=lambda row: row[:4])
    base = dict(open_hypotheses=sorted(hypotheses), missing_mandatory=missing, next=None, ranking=[
        dict(evidence_id=row[3], title=row[5].title, cost_units=row[2], pairs_separated=row[4], mandatory=row[5].mandatory,
             score=round(-row[1], 4)) for row in options],
        # Say that something is out of reach without naming it.
        restricted_exists=any(not d.permitted for d in documents), budget_left=budget)
    if len(hypotheses) <= 1 and not missing:
        return dict(base, stop_reason='ENOUGH_EVIDENCE')
    affordable = [row for row in options if row[2] <= budget]
    if not affordable:
        return dict(base, stop_reason='BUDGET_EXHAUSTED' if options else 'UNKNOWN_NO_USEFUL_SOURCE')
    best = affordable[0][5]
    why = ('Chứng từ bắt buộc của loại hồ sơ này' if best.mandatory else
           f'Phân biệt được {affordable[0][4]} cặp giả thuyết với chi phí {best.cost_units} đơn vị mô phỏng')
    return dict(base, next=dict(evidence_id=best.evidence_id, title=best.title, cost_units=best.cost_units, reason=why),
                stop_reason=None)


def follow(hypotheses: Collection[str], available: Iterable[Document], read, *, seen: Collection[str] = (),
           budget: int = 10, steps: int = DEFAULT_STEPS, order: list[str] | None = None) -> dict:
    """Run the plan with ``read(evidence_id) -> outcome | None``. ``order`` replaces ranking for the fixed baseline."""
    documents = {d.evidence_id: d for d in available}
    open_, seen, trail, spent = sorted(hypotheses), list(seen), [], 0
    while True:
        plan = rank_next(open_, documents.values(), seen, budget - spent)
        if plan['stop_reason']:
            break
        if len(trail) >= steps:
            plan = dict(plan, stop_reason='STEP_LIMIT')
            break
        pick = plan['next']['evidence_id']
        if order is not None:
            pick = next((e for e in order if e not in seen and documents[e].permitted
                         and documents[e].cost_units <= budget - spent), None)
            if pick is None:
                plan = dict(plan, stop_reason='BUDGET_EXHAUSTED')
                break
        doc = documents[pick]
        outcome = read(pick)
        spent += doc.cost_units
        seen.append(pick)
        open_ = narrow(open_, doc, outcome)
        trail.append(dict(evidence_id=pick, outcome=outcome, cost_units=doc.cost_units, open_after=open_))
    done = plan['stop_reason'] == 'ENOUGH_EVIDENCE' and len(open_) == 1
    return dict(status='EXPLAINED' if done else 'UNKNOWN', cause=open_[0] if done else None, open_hypotheses=open_,
                steps=trail, cost_units=spent, stop_reason=plan['stop_reason'], missing_mandatory=plan['missing_mandatory'])
