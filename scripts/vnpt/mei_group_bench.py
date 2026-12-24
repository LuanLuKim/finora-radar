"""Does sharing what other complaints saw of a source save reads, and does it cost right answers?

Complaints arrive in groups of k. In 'chung' the k share the state of every source, in 'rieng' they do not: there the sharing can only hurt.
The fixed order gets the same memory of dead sources, so its gain is not credited to learning.

python -B -m scripts.vnpt.mei_group_bench --out var/vnpt/mei-groups.json
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from .build import ROOT
from .mei_bench import HANDOFF, REWORK
from .mei_world import KINDS, MIX, SOURCES, VN, WORLDS, WRONG_TABLE, case, make
from .population import rng_for

from backend.investigation import mei, mei_groups                                   # noqa: E402
from backend.orchestrator.mei import complaint_of, index_of, learn_case             # noqa: E402

SIZES, CASES, WORLD = (3, 5, 10), 600, WORLDS['theo_cong']


def arrivals(seed: int, number: int, k: int, shared: bool) -> list[dict]:
    rng = rng_for(seed, 'mei-group', str(number), str(k), str(shared))
    partner, early = rng.choice(sorted(WORLD)), rng.random() < .35
    day = datetime(2026, rng.randrange(1, 12), rng.randrange(1, 6) if early else rng.randrange(6, 28), rng.randrange(7, 20), tzinfo=VN)
    draw = lambda: {s: rng.random() < (WORLD[partner][s][0 if early else 1] if s == 'ALLOCATION' else WORLD[partner][s]) for s in SOURCES}
    common, out = draw(), []
    for i in range(k):
        kind, at = rng.choices(KINDS, MIX[partner])[0], day + timedelta(minutes=5 * i)
        out.append(case(f'G{seed}-{number}-{i}', 'M-1', partner, kind, (at, at + timedelta(seconds=3)), rng.randrange(5, 200) * 10_000, common if shared else draw(),
                        wrong=kind in KINDS[1:3] and rng.random() < WRONG_TABLE, partial=kind == 'DOUBLE_CHARGE' and rng.random() < .15))
    return out


def states_of(index, steps) -> dict:
    return {s['source']: [r.fields for r in index.rows.values() if r.kind == 'mei_state' and r.fields['source'].startswith(s['source'] + ':')] for s in steps}


def job(spec: tuple) -> tuple:
    seed, k, shared = spec
    memory, blank, n = mei.Memory(), mei.Memory(), defaultdict(Counter)
    for c in make('theo_cong', seed + 5000, 500, 'train'):
        learn_case(memory, c, c['truth']['verdict'])
    ways = {'co_dinh': (dict(order=mei.FIXED), blank, False), 'co_dinh_nho': (dict(order=mei.FIXED), blank, True), 'mei': ({}, memory, False), 'mei_nho': ({}, memory, True)}
    for number in range(CASES // k):
        runs = defaultdict(list)
        for c in arrivals(seed, number, k, shared):
            index, complaint, truth = index_of(c['rows'], c['complaint']['as_of']), complaint_of(c['complaint']), c['truth']
            for name, (options, learned, remember) in ways.items():
                known = mei_groups.known_bad(complaint, index.as_of, runs[name]) if remember else []
                got = mei.investigate(index, complaint, learned, known={x['source']: x['status'] for x in known}, **options)
                runs[name].append(dict(case_id=complaint.case_id, partner_id=complaint.partner_id, as_of=index.as_of, states=states_of(index, got['steps'])))
                verdict, t = got['result']['verdict'], n[name]
                right = verdict == truth['verdict'] and got['result']['review_refund_vnd'] == truth['review_refund_vnd']
                t.update(cases=1, right=right, wrong=verdict is not None and not right, open=verdict is None, read_cost=got['cost'], skipped=len(known),
                         total=got['cost'] + (HANDOFF if verdict is None else 0 if right else REWORK))
    return k, shared, {name: dict(t) for name, t in n.items()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, default=10)
    parser.add_argument('--out', type=Path, default=ROOT / 'var/vnpt/mei-groups.json')
    args = parser.parse_args()
    tables = defaultdict(lambda: defaultdict(Counter))
    with ProcessPoolExecutor(4) as pool:
        for k, shared, part in pool.map(job, [(s, k, shared) for shared in (True, False) for k in SIZES for s in range(301, 301 + args.seeds)]):
            for name, counts in part.items():
                tables[f"{'chung' if shared else 'rieng'}-{k}"][name].update(counts)
    report = {t: {name: dict(c, cpci=round(c['total'] / c['right'], 3)) for name, c in rows.items()} for t, rows in tables.items()}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(dict(source='synthetic', tables=report), ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    for title, rows in report.items():
        print(f'\n{title:16}{"CPCI":>7}{"đọc/ca":>8}{"đúng":>7}{"sai":>5}{"mở":>6}{"bỏ qua":>8}')
        for name, r in rows.items():
            print(f"{name:16}{r['cpci']:7.2f}{r['read_cost'] / r['cases']:8.2f}{r['right']:7}{r['wrong']:5}{r['open']:6}{r['skipped']:8}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
