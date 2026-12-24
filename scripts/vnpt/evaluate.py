"""Score the product on one split. Labels are read here only, after every prediction is made.

python -B -m scripts.vnpt.evaluate --seed 44 --split holdout --out var/vnpt/metrics.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .build import ROOT, SPLITS, label_root, output_root

from backend.api.pipeline import run_pipeline                                    # noqa: E402
from backend.financial_intelligence import change_impact, rule_probe           # noqa: E402
from backend.investigation.evidence_planner import Document, follow            # noqa: E402
from backend.orchestrator.assurance import cashflow, load_context              # noqa: E402
from backend.policy_catalog.reference_rule import validate, validate_candidate  # noqa: E402
from . import oracle                                                             # noqa: E402

FIELDS = ('gross_order_vnd', 'valid_fee_vnd', 'valid_refund_vnd', 'expected_net_vnd', 'verified_received_vnd',
          'pending_vnd', 'outstanding_vnd', 'unverified_vnd', 'confirmed_loss_vnd')
BUCKETS = ('fee', 'refund', 'received', 'pending', 'outstanding', 'unverified')
NOTICE = dict(source_ref='notice', excerpt='notice', version='evaluation')


def rows_of(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line]


def predict(root: Path, approved: dict, candidates: list[dict]) -> dict:
    """Everything the product says, with no access to the label folder."""
    as_of = datetime.fromisoformat(json.loads((root / 'context/meta.json').read_text(encoding='utf-8'))['as_of'])
    out, rule = dict(cashflow={}, orders={}, impact={}, evidence={}, rules={}), validate({**approved, **NOTICE})
    started = time.perf_counter()
    run = run_pipeline(root / 'package', as_of)
    timing = dict(pipeline=time.perf_counter() - started)
    if run.failures:
        raise ValueError(f'pipeline failed for {sorted(run.failures)}')
    for result in run.results:
        mid, overlay = result.merchant_id, load_context(root / 'package', result.merchant_id)
        flow = cashflow(result.context, result.release, overlay)
        out['cashflow'][mid] = {k: flow[k] for k in FIELDS}
        orders = defaultdict(lambda: dict.fromkeys(BUCKETS, 0))
        for row in flow['breakdown']:
            orders[row['order_id']][row['bucket']] += row['amount_vnd'] or 0
        out['orders'].update(orders)
        index = change_impact.build_index([change_impact.RefRow.from_dict(r) for r in overlay['reference_events']], as_of)
        impact = change_impact.run(index, index, None, rule, verify=True)
        out['impact'][mid] = {k: impact[k] for k in ('changed_ids', 'touched_ids', 'rows_read', 'full_scan_rows_read',
                                                     'full_scan_equal', 'orders_total')}
        batches = defaultdict(list)
        for row in overlay['evidence_catalog']:
            batches[row['batch_id']].append(row)
        for batch, found in batches.items():
            documents = [Document(r['evidence_id'], r['source_id'], r['cost_units'], r['separates'], r['mandatory'],
                                  not r['restricted'], r['title']) for r in found]
            shows, names = {r['evidence_id']: r['reads_as'] for r in found}, overlay['meta']['hypotheses']
            fixed = sorted(d.evidence_id for d in documents)
            out['evidence'][batch] = {name: {k: answer[k] for k in ('status', 'cause', 'cost_units')} | {
                'reads': len(answer['steps'])} for name, answer in (
                    ('ranked', follow(names, documents, shows.get, budget=8)),
                    ('fixed_order', follow(names, documents, shows.get, budget=8, order=fixed)))}
    started = time.perf_counter()
    for row in candidates:
        trial = validate({**approved, **NOTICE, 'effective_to': row['approved_effective_to']})
        found = rule_probe.probe(trial, validate_candidate(row['candidate']))
        out['rules'][row['key']] = dict(verdict=found['verdict'], cases=found['cases'], rows=found['input_rows'])
    timing['rules'] = time.perf_counter() - started
    return dict(out, timing_seconds=timing)


def ratio(top: int, bottom: int) -> dict:
    return dict(numerator=top, denominator=bottom, value=round(top / bottom, 4) if bottom else None)


def evaluate(seed: int, split: str, base: Path | None = None) -> dict:
    base = Path(base) if base else ROOT / 'var'
    root, labels = output_root(base, seed, split), label_root(base, seed, split)
    config = json.loads((ROOT / 'datasets/vnpt/demo.json').read_text(encoding='utf-8'))
    approved, wrong = oracle.approved_rule(config), oracle.rule_mutations(config)
    # The product receives anonymous rules. Names and validity stay with the scorer.
    keyed = {hashlib.sha256(json.dumps(r['candidate'], sort_keys=True).encode()).hexdigest()[:10]: r for r in wrong}
    answers = predict(root, approved, [dict(key=k, candidate=r['candidate'],
                      approved_effective_to=r.get('approved_effective_to')) for k, r in sorted(keyed.items())])
    timing = answers.pop('timing_seconds')

    want_flow = json.loads((labels / 'cashflow.json').read_text(encoding='utf-8'))
    want_orders = {r['order_id']: r for r in rows_of(labels / 'expected_obligations.jsonl')}
    affected = {r['order_id'] for r in rows_of(labels / 'affected_cases.jsonl')}
    evidence = {r['batch_id']: r for r in rows_of(labels / 'required_evidence.jsonl')}
    wrong_orders = {oid: {b: [answers['orders'].get(oid, {}).get(b), row[b]] for b in BUCKETS
                          if answers['orders'].get(oid, {}).get(b) != row[b]} for oid, row in want_orders.items()}
    wrong_orders = {k: v for k, v in wrong_orders.items() if v}
    open_ = [oid for oid, r in want_orders.items() if r['outstanding'] or r['unverified']]
    closed_wrongly = [oid for oid in open_ if not (answers['orders'][oid]['outstanding'] or answers['orders'][oid]['unverified'])]
    clean = [oid for oid in want_orders if oid not in open_]
    held_wrongly = [oid for oid in clean if answers['orders'][oid]['outstanding'] or answers['orders'][oid]['unverified']]
    changed = {oid for row in answers['impact'].values() for oid in row['changed_ids']}

    def evidence_score(name):
        rows = {b: a[name] for b, a in answers['evidence'].items()}
        right = [b for b, a in rows.items() if a['status'] == 'EXPLAINED' and a['cause'] == evidence[b]['cause']]
        return dict(correct=ratio(len(right), len(rows)), wrong=[b for b, a in rows.items() if a['status'] == 'EXPLAINED' and b not in right],
                    unknown=ratio(sum(a['status'] == 'UNKNOWN' for a in rows.values()), len(rows)),
                    cost_units=sum(a['cost_units'] for a in rows.values()), reads=sum(a['reads'] for a in rows.values()))

    good = {'effective_to': None, **next(r['candidate'] for r in wrong if r['valid'])}
    verdicts = {r['mutant_id']: dict(expected_valid=r['valid'], **answers['rules'][k]) for k, r in keyed.items()}
    bad = {k: v for k, v in verdicts.items() if not v['expected_valid']}
    confirmed = [k for k, v in bad.items() if v['verdict'] == 'BLOCKED' and oracle.violates(
        v['rows'], good, next(r['candidate'] for r in wrong if r['mutant_id'] == k))]
    total = len(FIELDS) * len(want_flow)
    correct = sum(answers['cashflow'][m][f] == want_flow[m][f] for m in want_flow for f in FIELDS)
    commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return dict(
        seed=seed, split=split, head=commit, source='synthetic', ocr='not measured', llm='not measured',
        predictions_digest=hashlib.sha256(json.dumps(answers, sort_keys=True).encode()).hexdigest(),
        h1=dict(cashflow_fields_correct=correct, cashflow_fields_total=total, orders=len(want_orders),
                orders_wrong=wrong_orders, closed_wrongly=ratio(len(closed_wrongly), len(open_)),
                kept_open_wrongly=ratio(len(held_wrongly), len(clean)),
                error_vnd=sum(abs((a or 0) - b) for row in wrong_orders.values() for a, b in row.values())),
        h2=dict(batches=len(answers['evidence']), ranked=evidence_score('ranked'), fixed_order=evidence_score('fixed_order'),
                minimum_cost=sum(evidence[b]['minimum_cost'] or 0 for b in answers['evidence']), unit='simulated cost units'),
        h3=dict(recall=ratio(len(changed & affected), len(affected)), precision=ratio(len(changed & affected), len(changed)),
                equals_full_scan=all(r['full_scan_equal'] for r in answers['impact'].values()),
                rows_read=sum(r['rows_read'] for r in answers['impact'].values()),
                full_scan_rows_read=sum(r['full_scan_rows_read'] for r in answers['impact'].values())),
        h4=dict(mutants_found=ratio(len(confirmed), len(bad)), valid_rules_blocked=ratio(
                    sum(v['verdict'] == 'BLOCKED' for v in verdicts.values() if v['expected_valid']), len(verdicts) - len(bad)),
                rules={k: dict(verdict=v['verdict'], cases=v['cases'], rows=len(v['rows'])) for k, v in sorted(verdicts.items())}),
        timing_seconds={k: round(v, 3) for k, v in timing.items()},
        limits=['Dữ liệu tự sinh, quy mô nhỏ. Không suy ra độ chính xác ngoài thực tế.',
                'Luật lỗi dùng chung cho mọi phân vùng, nên H4 không phải phép đo holdout độc lập.'])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=44)
    parser.add_argument('--split', choices=SPLITS, default='holdout')
    parser.add_argument('--base', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    report = evaluate(args.seed, args.split, args.base)
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + '\n', encoding='utf-8')
    print(text)
    ok = report['h1']['cashflow_fields_correct'] == report['h1']['cashflow_fields_total'] and report['h3']['equals_full_scan']
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
