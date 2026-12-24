"""Check one built split end to end. python -B -m scripts.vnpt.validate --seed 44 --split demo"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .build import ROOT, SPLITS, label_root, output_root
from .exporter import package_digest, tree_digest

from backend.api.pipeline import run_pipeline                      # noqa: E402
from backend.data_integration.profiles import BTC_PROFILE         # noqa: E402
from backend.data_integration.service import ingest_package       # noqa: E402

LABEL_WORDS = re.compile(r'NOT_SETTLED|CREDIT_NOT_SEEN|CAPTURED_TWICE|FEE_ABOVE_CONTRACT|CODE_FORMAT|CREDIT_WITHOUT_ORDER'
                         r'|MUT-\d|ground_truth|"cause"|"truth"')
LEGACY = re.compile(r'H4B|Hack4Biz|VPBank|MCH-0\d\d|MCH-90\d', re.IGNORECASE)


def read(path: Path) -> list[dict]:
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def check_tables(package: Path) -> tuple[list[str], dict]:
    problems, t = [], {}
    for spec in BTC_PROFILE.collections:
        if not (package / spec.file).is_file():
            return [f'missing {spec.file}'], {}
        t[spec.name] = read(package / spec.file)
    owner = {row['order_id']: row['merchant_id'] for row in t['sales_orders']}
    batch = {row['settlement_id']: row for row in t['settlements']}
    for name in ('payments', 'refunds', 'gl_journal', 'ar_subledger'):
        problems += [f"{name}: order {row['order_id']} is unknown or belongs to another merchant" for row in t[name]
                     if row['order_id'] and owner.get(row['order_id']) != row['merchant_id']]
    problems += [f"order_lines: unknown order {row['order_id']}" for row in t['order_lines'] if row['order_id'] not in owner]
    totals, journals, running = defaultdict(int), defaultdict(int), {}
    for row in t['settlement_lines']:
        if batch.get(row['settlement_id'], {}).get('merchant_id') != row['merchant_id']:
            problems.append(f"settlement_lines: {row['line_id']} has no batch of its merchant")
        totals[row['settlement_id']] += int(row['amount_vnd'])
    problems += [f'settlement {key} does not add up' for key, row in batch.items() if totals[key] != int(row['net_vnd'])]
    for row in t['gl_journal']:
        journals[row['journal_id']] += int(row['debit_vnd']) - int(row['credit_vnd'])
    problems += [f'journal {key} does not balance' for key, value in journals.items() if value]
    opening = {row['merchant_id']: int(row['opening_balance_vnd']) for row in t['bank_accounts']}
    for row in t['bank_statement']:
        mid = row['merchant_id']
        running[mid] = running.get(mid, opening[mid]) + int(row['amount_vnd'])
        if running[mid] != int(row['balance_after_vnd']):
            problems.append(f"bank balance breaks at {row['statement_line_id']}")
    return problems, {name: len(rows) for name, rows in t.items()}


def validate(seed: int, split: str, base: Path | None = None) -> dict:
    base = Path(base) if base else ROOT / 'var'
    root, labels = output_root(base, seed, split), label_root(base, seed, split)
    report = dict(split=split, seed=seed, problems=[], rows={}, merchants={})
    problems = report['problems']
    if not (root / 'BUILD.json').is_file() or not (labels / 'BUILD.json').is_file():
        problems.append('split has not been built')
        return report
    package, meta = root / 'package', json.loads((root / 'context/meta.json').read_text(encoding='utf-8'))
    found, report['rows'] = check_tables(package)
    problems += found
    if found:
        return report
    if meta['package_digest'] != package_digest(package):
        problems.append('context belongs to another package')
    for path in sorted(p for p in root.rglob('*') if p.is_file()):
        text = path.read_text(encoding='utf-8-sig')
        if LABEL_WORDS.search(text):
            problems.append(f'label leaks into {path.relative_to(root)}')
        if LEGACY.search(text):
            problems.append(f'legacy data marker in {path.relative_to(root)}')
    as_of = datetime.fromisoformat(meta['as_of'])
    intake = ingest_package(package, receipt_id='RCPT-VALIDATE', received_at=as_of)
    for mid, snapshot in intake.snapshots.items():
        problems += [f'{mid}: intake {issue.code}' for issue in snapshot.issues]
    run = run_pipeline(package, as_of)
    problems += [f'{mid}: {items[0]}' for mid, items in run.failures.items()]
    for result in run.results:
        release = result.release
        codes = {o.primary_code for o in release.orders}
        report['merchants'][result.merchant_id] = dict(orders=len(release.orders), codes=sorted(codes),
            obligations=len(release.obligations), matched_batches=sum(l.relation == 'settlement->bank' for l in release.links))
        if 'NONE' not in codes or not release.obligations:
            problems.append(f'{result.merchant_id}: needs both a clean order and an open obligation')
    if len(run.results) < 2:
        problems.append('fewer than two merchants')
    report['content_digest'] = tree_digest(package)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=44)
    parser.add_argument('--split', choices=SPLITS, default='demo')
    parser.add_argument('--base', type=Path)
    args = parser.parse_args()
    report = validate(args.seed, args.split, args.base)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 1 if report['problems'] else 0


if __name__ == '__main__':
    sys.exit(main())
