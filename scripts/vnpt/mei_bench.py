"""Cost per correct investigation (CPCI) of MEI and of simpler habits, with the same rules, reads and stopping test.

python -B -m scripts.vnpt.mei_bench --out var/vnpt/mei.json
"""
from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .build import ROOT
from .mei_world import WORLDS, make

from backend.investigation import mei                                             # noqa: E402
from backend.orchestrator.mei import complaint_of, index_of, learn_case            # noqa: E402

# Assumed units, fixed before the first run: a case passed to a person, and a wrong answer found later.
HANDOFF, REWORK = 15, 40
SIZES = (0, 50, 100, 250, 500, 1000)


def orders(memory: mei.Memory, complaint) -> dict:
    share = lambda key: (lambda g: g[0] / g[1] if g[1] else .5)(memory.usable.get(key, (0, 0)))
    by = lambda keyed: tuple(sorted(mei.SOURCES, key=lambda s: (-keyed(s), mei.FIXED.index(s))))
    return dict(tan_suat=by(lambda s: share((s,))), tan_suat_theo_cong=by(lambda s: share((*complaint.context, s))))


def solve(case: dict, memory: mei.Memory, only=None) -> dict:
    index, complaint, blank = index_of(case['rows'], case['complaint']['as_of']), complaint_of(case['complaint']), mei.Memory()
    ranked = orders(memory, complaint)
    ways = dict(doc_tat_ca=dict(memory=blank, read_all=True), co_dinh=dict(memory=blank, order=mei.FIXED),
                tan_suat=dict(memory=blank, order=ranked['tan_suat']), tan_suat_theo_cong=dict(memory=blank, order=ranked['tan_suat_theo_cong']),
                mei_chua_hoc=dict(memory=blank), mei_da_hoc=dict(memory=memory),
                mei_da_hoc_hai_nguon=dict(memory=memory, cross_check=True),
                mei_B=dict(memory=memory, known=mei.unready(index, complaint), second_from=mei.SECOND_FROM),
                mei_C=dict(memory=memory, known=mei.unready(index, complaint), second_from=mei.SECOND_FROM, doubt_from=mei.DOUBT_FROM))
    out = {}
    for name, options in ways.items():
        if only and name not in only:
            continue
        options = dict(options)
        out[name] = mei.investigate(index, complaint, options.pop('memory'), **options)
    return out


def tally(cases: list[dict], memory: mei.Memory, only=None) -> dict:
    n, minutes = defaultdict(Counter), defaultdict(list)
    for case in cases:
        truth = case['truth']
        for name, got in solve(case, memory, only).items():
            verdict, c = got['result']['verdict'], n[name]
            right = verdict == truth['verdict'] and got['result']['review_refund_vnd'] == truth['review_refund_vnd']
            c['cases'] += 1
            c['reads'] += len(got['steps'])
            c['read_cost'] += got['cost']
            c['correct'] += right
            c['wrong'] += verdict is not None and not right
            c['wrong_from_wrong_table'] += verdict is not None and not right and truth['wrong_table']
            c['open'] += verdict is None
            c['open_rightly'] += verdict is None and not truth['solvable']
            c['solvable'] += truth['solvable']
            c['total_cost'] += got['cost'] + (HANDOFF if verdict is None else 0 if right else REWORK)
            minutes[name].append(got['minutes'])
    return dict(counts={k: dict(v) for k, v in n.items()}, minutes=dict(minutes))


def job(spec: tuple) -> tuple:
    kind, world, seed, size, count = spec
    memory = mei.Memory()
    for case in make('theo_cong' if world == 'doi_nguon' else world, seed + 5000, size, 'train'):
        learn_case(memory, case, case['truth']['verdict'])
    if world == 'doi_nguon' and kind == 'relearn':                 # new verified cases after the sources changed
        for case in make(world, seed + 9000, 250, 'train'):
            learn_case(memory, case, case['truth']['verdict'])
    only = None if kind == 'main' else ('mei_da_hoc', 'tan_suat_theo_cong', 'co_dinh')
    return kind, world, size, tally(make(world, seed, count, 'holdout'), memory, only)


def summary(parts: list[dict]) -> dict:
    out = {}
    for name in parts[0]['counts']:
        c, minutes = Counter(), []
        for part in parts:
            c.update(part['counts'][name])
            minutes += part['minutes'][name]
        minutes.sort()
        per_seed = [p['counts'][name]['total_cost'] / max(1, p['counts'][name]['correct']) for p in parts]
        out[name] = dict(c, cpci=round(c['total_cost'] / c['correct'], 3), read_cost_per_case=round(c['read_cost'] / c['cases'], 3),
                         reads_per_case=round(c['reads'] / c['cases'], 3), coverage=round(c['correct'] / c['solvable'], 4),
                         minutes_p50=minutes[len(minutes) // 2], minutes_p90=minutes[int(len(minutes) * .9)],
                         cpci_by_seed=[round(v, 2) for v in per_seed], cpci_spread=round(statistics.pstdev(per_seed), 3))
    return out


def measure(seeds, count: int = 400, workers: int = 4, sizes=SIZES) -> dict:
    specs = [('main', w, s, 500, count) for w in WORLDS for s in seeds] + [('curve', 'theo_cong', s, n, count) for n in sizes for s in seeds] + [
        ('relearn', 'doi_nguon', s, 500, count) for s in seeds]
    groups = defaultdict(list)
    with ProcessPoolExecutor(workers) as pool:
        for kind, world, size, part in pool.map(job, specs):
            groups[kind, world, size].append(part)
    return dict(source='synthetic', seeds=list(seeds), cases_per_seed=count, learned_from=500, units=dict(handoff=HANDOFF, rework=REWORK),
                worlds={w: summary(groups['main', w, 500]) for w in WORLDS},
                curve={str(n): summary(groups['curve', 'theo_cong', n]) for n in sizes},
                after_new_cases=summary(groups['relearn', 'doi_nguon', 500]),
                limits=['mei_B và mei_C: mọi nguồn hỏng đều lộ ở mốc đồng bộ và việc kiểm là miễn phí, nên đây là trường hợp thuận lợi.', 'Hồ sơ, độ tin cậy của nguồn và chi phí đều do nhóm giả định. Không suy ra mức tiết kiệm ngoài thực tế.'])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, default=10)
    parser.add_argument('--out', type=Path, default=ROOT / 'var/vnpt/mei.json')
    args = parser.parse_args()
    report = measure(range(201, 201 + args.seeds))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    for title, table in [*report['worlds'].items(), ('doi_nguon + 250 ca mới', report['after_new_cases'])]:
        print(f'\n{title}\n{"":24}{"CPCI":>7}{"đọc/ca":>8}{"đúng":>7}{"sai":>5}{"mở":>6}{"phủ":>8}{"P50":>5}{"P90":>5}')
        for name, r in table.items():
            print(f"{name:24}{r['cpci']:7.2f}{r['reads_per_case']:8.2f}{r['correct']:7}{r['wrong']:5}{r['open']:6}{r['coverage']:8.3f}{r['minutes_p50']:5}{r['minutes_p90']:5}")
    print('\nhọc từ bao nhiêu ca:', {n: {k: r['cpci'] for k, r in t.items()} for n, t in report['curve'].items()})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
