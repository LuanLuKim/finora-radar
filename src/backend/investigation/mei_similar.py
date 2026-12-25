"""Older complaints that met the same obstacle, and how they ended. A reminder for a person, never evidence.

Every complaint here looks alike, two notices of one amount, so looks are ignored. Two cases are linked by typed relations
between what was observed, and at least one of them must be an obstacle. The answer of the open case is never compared.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping

from . import mei

OBSTACLE = {'SOURCE': 3, 'CONFLICT': 4, 'REFERENCE': 4}
CONTEXT = {'PARTNER': 2, 'CHARGES': 1, 'TIMING': 1}
MIN_COUNT = 5                                      # below this a count says little and could point at one case


def facts(run: Mapping, partner_id: str, timing: str) -> dict:
    """What one run observed. ``timing`` is the part of the month, known before any read."""
    result = run['result']
    bad = {(s['source'], s['status']) for s in (*run['steps'], *run.get('skipped', ())) if s['status'] != mei.OK}
    clash = None if run['stop_reason'] != 'CONFLICT' else 'charges' if result['charged_times'] is None else 'links'
    return dict(partner_id=partner_id, timing=timing, bad=bad, conflict=clash, misread=bool(run.get('rewritten')), charged=result['charged_times'])


def relations(a: Mapping, b: Mapping) -> list[dict]:
    """How two cases are linked, obstacles first."""
    out = [dict(kind='SOURCE', source=s, status=status) for s, status in sorted(a['bad'] & b['bad'], key=lambda x: list(mei.SOURCES).index(x[0]))]
    if a['conflict'] and a['conflict'] == b['conflict']:
        out.append(dict(kind='CONFLICT', about=a['conflict']))
    if a['misread'] and b['misread']:
        out.append(dict(kind='REFERENCE'))
    if not out:
        return []
    if a['partner_id'] == b['partner_id']:
        out.append(dict(kind='PARTNER', partner_id=a['partner_id']))
    if a['charged'] is not None and a['charged'] == b['charged']:
        out.append(dict(kind='CHARGES', times=a['charged']))
    if a['timing'] == b['timing']:
        out.append(dict(kind='TIMING', timing=a['timing']))
    return out


def similar(target: Mapping, others: Iterable[Mapping], limit: int = 3) -> list[dict]:
    """``others``: case_id, runs (each with ``facts``), oldest first. The run that met the most of the same obstacles speaks for its case."""
    weigh = lambda links: sum((OBSTACLE | CONTEXT)[x['kind']] for x in links)
    found = []
    for other in others:
        links, at = max(((relations(target, r['facts']), i) for i, r in enumerate(other['runs'])), key=lambda x: (weigh(x[0]), -x[1]), default=([], 0))
        if links:
            found.append(dict(case_id=other['case_id'], score=weigh(links), relations=links, run=other['runs'][at]['run'], **_ending(other, at)))
    return sorted(found, key=lambda x: (-x['score'], x['verified'] is None, x['case_id']))[:limit]


def _ending(other: Mapping, at: int) -> dict:
    """What happened to that case after the obstacle: its answer, what brought it, and whether an answer was overturned."""
    runs, met = other['runs'], other['runs'][at]
    last = next((r for r in reversed(runs) if r['verdict'] and not r['refuted']), None)
    helped = sorted(set(last['good']) - set(met['good'])) if last and met['verdict'] is None and last['run'] > met['run'] else []
    return dict(verdict=last and last['verdict'], helped_by=helped, overturned=any(r['refuted'] for r in runs), verified=other.get('verified'))


def precedent(target: Mapping, history: Iterable[Mapping]) -> dict | None:
    """Counts over verified cases of the same partner that met every obstacle of this one. No case of the history is named."""
    if not target['bad'] or target['conflict']:
        return None
    same = [h['verified'] for h in history if h['facts']['partner_id'] == target['partner_id'] and target['bad'] <= h['facts']['bad']
            and target['charged'] in (None, h['facts']['charged'])]
    if len(same) < MIN_COUNT:
        return None
    return dict(cases=len(same), verdicts=dict(sorted(Counter(same).items(), key=lambda x: (-x[1], x[0]))))
