"""Measure H5, H6 and H7 over several seeds. python -B -m scripts.vnpt.evidence_bench --out var/vnpt/evidence.json"""
from __future__ import annotations

import argparse
import json
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

from . import evidence_faults as faults_of
from .build import CONFIG, ROOT, build
from .injectors import inject
from .population import build_clean, render, rng_for

from backend.api.pipeline import run_pipeline                                    # noqa: E402
from backend.investigation import evidence_graph, sufficiency                  # noqa: E402
from backend.orchestrator import assurance                                       # noqa: E402

SCENARIOS = 5


def _h6(rows, results, want, flagged) -> Counter:
    """Score the product and two simpler habits on the same damaged evidence."""
    n = Counter()
    paid = {r.fields['bank_reference'] for r in rows if r.kind == 'settlements' and r.fields['status'] == 'paid'}
    seen = {r.fields['end_to_end_id'] for r in rows if r.kind == 'bank_statement' and r.permitted and r.merchant_id != 'MCH-OTHER'}
    refs = {r.fields['settlement_id']: r.fields['bank_reference'] for r in rows if r.kind == 'settlements'}
    txn = {}
    for r in rows:
        if r.kind == 'payments':
            txn.setdefault(r.fields['order_id'], set()).add(r.fields['provider_txn_id'])
    batch = {}
    for r in rows:
        if r.kind == 'settlement_lines':
            batch.setdefault(r.fields['provider_txn_id'], set()).add(refs[r.fields['settlement_id']])
    for oid, truth in want.items():
        mid = truth['merchant_id']
        got = {c: results[mid, oid, c]['status'] for c in sufficiency.CLAIMS}
        linked = {ref for t in txn.get(oid, ()) for ref in batch.get(t, ())}
        says = dict(radar=got['MERCHANT_RECEIVED'] == 'VERIFIED', psp_file=bool(linked & paid), bank_ref=bool(linked & seen))
        full = dict(radar=got['AMOUNT_CORRECT'] == 'VERIFIED', psp_file=says['psp_file'], bank_ref=says['bank_ref'] and oid not in flagged)
        n['orders'] += 1
        n['received_true'] += truth['received'] == 'VERIFIED'
        n['amount_true'] += truth['amount_verified']
        n['status_right'] += got['MERCHANT_RECEIVED'] == truth['received']
        n['ready_wrong'] += got['READY_TO_RESOLVE'] == 'VERIFIED' and not truth['amount_verified']
        n['ready_missed'] += got['READY_TO_RESOLVE'] != 'VERIFIED' and truth['amount_verified']
        for who in says:
            n[f'{who}_received_wrong'] += says[who] and truth['received'] != 'VERIFIED'
            n[f'{who}_received_missed'] += not says[who] and truth['received'] == 'VERIFIED'
            n[f'{who}_amount_wrong'] += full[who] and not truth['amount_verified']
            n[f'{who}_amount_missed'] += not full[who] and truth['amount_verified']
    return n


def _h5(rows, as_of, world, tables, chosen, flagged) -> Counter:
    """Each fault arrives alone, as one update of clean evidence."""
    n, before = Counter(), evidence_graph.build(rows, as_of)
    start = faults_of.expected(world, tables, [])
    for fault in chosen:
        graph = evidence_graph.Graph()
        first = sufficiency.assess_all(before, graph)
        after = evidence_graph.build(faults_of.damage(rows, fault, as_of), as_of)
        out = sufficiency.reassess(before, after, graph, first)
        n['updates'] += 1
        whole = sufficiency.assess_all(after, evidence_graph.Graph())
        n['equal_full_scan'] += out['results'] == whole
        moved = {k[1] for k in first if first[k]['status'] != whole[k]['status']}
        want = faults_of.expected(world, tables, [fault])
        # Orders the independent answer says must move, whatever the product thinks.
        must = {oid for oid in want if want[oid] != start[oid]}
        reported = {k[1] for k in out['changed']}
        n['must_move'] += len(must)
        n['must_move_found'] += len(must & reported)
        n['must_move_flagged_only'] += len(must & flagged)
        n['moved_without_reason'] += len(moved - must)
        n['orders_reassessed'] += out['orders_reassessed']
        n['orders_total'] += out['orders_total']
        n['rows_read'] += out['rows_read']
        n['full_rows_read'] += out['full_rows_read']
    return n


def _h7(state, world, mid, rng) -> Counter:
    n = Counter()
    for _ in range(SCENARIOS):
        rail, start = 'CARD', date(2026, 9, 1) + timedelta(days=rng.randrange(85))
        bps, days = rng.choice([None, rng.randrange(50, 400)]), rng.randrange(0, 6)
        got = assurance.scenario(state, 'P01', rail, start, percent_bps=bps, due_days=days)
        base, trial = (faults_of.terms_result(world, mid, rail, start, *spec) for spec in ((None, None), (bps, days)))
        as_of, wanted = state['ctx'].as_of.date().isoformat(), {}
        for name, rows in (('baseline', base), ('scenario', trial)):
            schedule = Counter()
            for row in rows.values():
                schedule[row['due'].isoformat()] += row['net']
            wanted[name] = dict(fee_vnd=sum(r['fee'] for r in rows.values()), net_vnd=sum(r['net'] for r in rows.values()),
                                due_vnd=sum(v for k, v in schedule.items() if k <= as_of), schedule=dict(sorted(schedule.items())))
        for name in wanted:
            for key, value in wanted[name].items():
                n['figures'] += 1
                n['figures_right'] += got[name][key] == value
        changed = sorted(o for o in base if (base[o]['fee'], base[o]['due']) != (trial[o]['fee'], trial[o]['due']))
        n['changed_right'] += sorted(got['changed_ids']) == changed
        n['scenarios'] += 1
        n['error_vnd'] += abs(got['delta']['net_vnd'] - (wanted['scenario']['net_vnd'] - wanted['baseline']['net_vnd']))
        n['dates'] += len(trial)
        n['dates_wrong_calendar_days'] += sum(r['due'] != r['naive'] for r in trial.values())
        n['bank_unchanged'] += got['bank_recorded_vnd'] == state['flow']['verified_received_vnd']
    return n


def one(job: tuple[int, str]) -> dict:
    seed, split = job
    config, total = json.loads(CONFIG.read_text(encoding='utf-8')), dict(h5=Counter(), h6=Counter(), h7=Counter())
    with tempfile.TemporaryDirectory() as folder:
        package = build(seed, split, Path(folder)) / 'package'
        world = inject(build_clean(config, split, seed))
        tables, as_of = render(world), datetime.fromisoformat(config['as_of'])
        run = run_pipeline(package, as_of)
        if run.failures:
            raise ValueError(f'pipeline failed for {sorted(run.failures)}')
        chosen = faults_of.choose(world, tables)
        for result in run.results:
            mid = result.merchant_id
            own = [f for f in chosen if f['merchant_id'] == mid]
            rows = assurance.evidence_rows(result.context, result.release)
            flagged = {o.order_id for o in result.release.orders if o.primary_code != 'NONE'}
            damaged = rows
            for fault in own:
                damaged = faults_of.damage(damaged, fault, as_of.isoformat())
            index = evidence_graph.build(damaged, as_of.isoformat())
            want = {k: v for k, v in faults_of.expected(world, tables, own).items() if v['merchant_id'] == mid}
            total['h6'] += _h6(damaged, sufficiency.assess_all(index, evidence_graph.Graph()), want, flagged)
            total['h5'] += _h5(rows, as_of.isoformat(), world, tables, own, flagged)
            state = assurance.prepare(result.context, result.release, package)
            total['h7'] += _h7(state, world, mid, rng_for(seed, split, mid, 'scenario'))
        total['faults'] = Counter(f['kind'] for f in chosen)
    return total


def measure(seeds, splits=('dev', 'holdout'), workers: int = 4) -> dict:
    out = dict(h5=Counter(), h6=Counter(), h7=Counter(), faults=Counter())
    jobs = [(seed, split) for seed in seeds for split in splits]
    with ProcessPoolExecutor(workers) as pool:
        for part in pool.map(one, jobs):
            for name in out:
                out[name].update(part[name])
    return dict(seeds=list(seeds), splits=list(splits), source='synthetic', **{k: dict(sorted(v.items())) for k, v in out.items()},
                limits=['Dữ liệu và lỗi bằng chứng đều tự sinh. Không suy ra độ chính xác ngoài thực tế.',
                        'Số dòng đọc không gồm chi phí dựng chỉ mục.'])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, default=10, help='how many seeds, starting at 101')
    parser.add_argument('--out', type=Path, default=ROOT / 'var/vnpt/evidence.json')
    args = parser.parse_args()
    report = measure(range(101, 101 + args.seeds))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
