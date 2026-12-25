"""What several complaints show together: a source that is unusable for all of them, or a reference written another way.

Complaints share facts about sources, never conclusions. One odd case proves nothing, and one case that could use the source
is enough to read it again.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta

from . import mei

REMEMBER = timedelta(hours=4)
MIN_BAD, MIN_PATTERN = 2, 3


def usable(complaint: mei.Complaint, source: str, states: Iterable[Mapping]) -> bool:
    """Would this source, as another case saw it, cover this complaint?"""
    if source == 'ALLOCATION':
        return any(s['period'] == complaint.period for s in states)
    need = datetime.fromisoformat(complaint.opened_at) if source == 'REVERSALS' else complaint.last + mei.SETTLE
    return any(datetime.fromisoformat(s['synced_to']) >= need for s in states)


def known_bad(complaint: mei.Complaint, as_of: str, others: Iterable[Mapping], own: Iterable[str] = ()) -> list[dict]:
    """Sources not worth reading again. ``others`` are runs of other cases: case_id, partner_id, as_of, states. ``own`` were read or attached here."""
    now, seen, skip = datetime.fromisoformat(as_of), defaultdict(lambda: ([], [])), set(own)
    for run in others:
        age = now - datetime.fromisoformat(run['as_of'])
        if run['partner_id'] != complaint.partner_id or run['case_id'] == complaint.case_id or not timedelta(0) <= age <= REMEMBER:
            continue
        for source, states in run['states'].items():
            if states and source not in skip:
                seen[source][usable(complaint, source, states)].append(run['case_id'])
    return [dict(source=s, status=mei.STALE if s == 'ALLOCATION' else mei.LAGGING, from_cases=sorted(set(seen[s][0])))
            for s in mei.SOURCES if s in seen and not seen[s][1] and len(set(seen[s][0])) >= MIN_BAD]


def groups(cases: Iterable[Mapping]) -> list[dict]:
    """Cases of one partner and month held back by one source. Each case: case_id, partner_id, period, run (its newest)."""
    found = defaultdict(lambda: dict(cases=[], open=[], saved=0))
    for case in cases:
        run = case['run']
        bad = {s['source'] for s in run['steps'] if s['status'] != mei.OK} | {s['source'] for s in run.get('skipped', ())}
        wanted = {m['source'] for m in run['result']['missing']}
        for source in bad:
            g = found[case['partner_id'], case['period'], source]
            g['cases'].append(case['case_id'])
            if source in wanted:
                g['open'].append(case['case_id'])
            g['saved'] += sum(s['cost'] for s in run.get('skipped', ()) if s['source'] == source and s['from_cases'])
    out = [dict(partner_id=p, period=month, source=s, title=mei.SOURCES[s].title, provider=mei.SOURCES[s].provider, cases=sorted(g['cases']),
                open=sorted(g['open']), saved=g['saved']) for (p, month, s), g in found.items() if len(g['cases']) >= MIN_BAD]
    return sorted(out, key=lambda g: (-len(g['open']), -len(g['cases']), g['partner_id'], g['source']))


def patterns(cases: Iterable[Mapping]) -> list[dict]:
    """The same extra prefix on the references of several cases. Each case: case_id, partner_id, channel, notices, entries (ids in the ledger)."""
    found = defaultdict(lambda: dict(cases=set(), days=[], sample=None))
    for case in cases:
        for _, at, ref in case['notices']:
            if not ref or ref in case['entries']:
                continue
            tails = [e for e in case['entries'] if ref.endswith(e) and ref != e]
            if len(tails) != 1:                      # none, or more than one way to read it
                continue
            g = found[case['partner_id'], case['channel'], ref[:-len(tails[0])]]
            g['cases'].add(case['case_id'])
            g['days'].append(at[:10])
            g['sample'] = g['sample'] or dict(notice=ref, ledger=tails[0])
    return [dict(partner_id=p, channel=channel, prefix=prefix, cases=sorted(g['cases']), first_seen=min(g['days']), sample=g['sample'])
            for (p, channel, prefix), g in sorted(found.items()) if len(g['cases']) >= MIN_PATTERN]
