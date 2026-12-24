"""Build one reproducible split. python -B -m scripts.vnpt.build --seed 44 --split demo"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

from . import exporter, injectors, oracle          # noqa: E402
from .population import World, build_clean, order_id, render   # noqa: E402

CONFIG = ROOT / 'datasets/vnpt/demo.json'
SPLITS = ('demo', 'dev', 'holdout')
VERSION = 'finora-rca-bench-0.1.1'


def output_root(base: Path, seed: int, split: str) -> Path:
    return base / 'vnpt' / f'seed-{seed}' / split


def label_root(base: Path, seed: int, split: str) -> Path:
    return base / 'vnpt-private' / f'seed-{seed}' / split


def check_clean(world: World, tables: dict) -> None:
    """Invariants of the world before any fault: batches equal credits, journals balance."""
    lines, journals = defaultdict(int), defaultdict(int)
    for row in tables['settlement_lines']:
        lines[row['settlement_id']] += row['amount_vnd']
    credit = {row['end_to_end_id']: row['amount_vnd'] for row in tables['bank_statement']}
    for row in tables['settlements']:
        if not lines[row['settlement_id']] == row['net_vnd'] == credit.get(row['bank_reference']):
            raise ValueError(f"clean batch does not balance: {row['settlement_id']}")
    for row in tables['gl_journal']:
        journals[row['journal_id']] += row['debit_vnd'] - row['credit_vnd']
    if any(journals.values()):
        raise ValueError('clean journal does not balance')
    if any(sale.captures != 1 or sale.extra_fee or not sale.settled or not sale.credited for sale in world.sales):
        raise ValueError('clean world already holds a fault')


def reference_rows(world: World, tables: dict) -> list[dict]:
    """Both sides of the reference code, each with the time it became visible."""
    batch = {row['provider_txn_id']: row['settlement_id'] for row in tables['settlement_lines']}
    paid = defaultdict(list)
    for row in tables['payments']:
        paid[row['order_id']].append(row)
    rows, partner = [], world.config['partner']['id']
    for index, sale in enumerate(world.sales):
        oid = order_id(world, index)
        group = next((batch[p['provider_txn_id']] for p in paid[oid] if p['provider_txn_id'] in batch), None)
        shared = dict(merchant_id=sale.merchant_id, partner_id=partner, rail=sale.rail, amount_vnd=sale.amount,
                      day=sale.at.date().isoformat(), origin='synthetic')
        rows.append(dict(shared, row_id=f'SHOP-{oid[4:]}', side='internal', order_id=oid, code=sale.code,
                         group_id=group, available_at=sale.at.isoformat()))
        for payment in paid[oid]:
            seen = (sale.at + timedelta(days=1)).replace(hour=6, minute=0)
            rows.append(dict(shared, row_id=f"PSP-{payment['payment_id'][4:]}", side='partner', order_id=None,
                             code=sale.partner_code, group_id=group, available_at=seen.isoformat()))
    return rows


def policy_rows(world: World, tables: dict) -> list[dict]:
    change = world.config['code_change']
    rows = [dict(kind='contract', merchant_id=c['merchant_id'], policy_id=c['contract_id'], partner_id=c['provider_code'],
                 rail=c['method_code'], effective_from=c['effective_from'], effective_to=c['effective_to'] or None,
                 percent_bps=c['percent_bps'], recorded_at=c['effective_from'] + 'T00:00:00+07:00', origin='synthetic')
            for c in tables['merchant_provider_contracts']]
    return rows + [dict(kind='notice', merchant_id=plan['merchant_id'], policy_id=change['notice'],
                        sample_id=change['notice'], recorded_at=change['announced_at'], origin='synthetic')
                   for plan in world.merchants]


def write_split(target: Path, labels: Path, config: dict, seed: int, split: str) -> None:
    world = build_clean(config, split, seed)
    check_clean(world, render(world))
    injectors.inject(world)
    tables = render(world)
    exporter.write_package(target / 'package', tables)
    catalog = oracle.evidence_rows(world, tables)
    context = target / 'context'
    exporter.write_jsonl(context / 'reference_events.jsonl', reference_rows(world, tables))
    exporter.write_jsonl(context / 'policy_versions.jsonl', policy_rows(world, tables))
    exporter.write_jsonl(context / 'evidence_catalog.jsonl', catalog)
    exporter.write_jsonl(context / 'stores.jsonl', [dict(order_id=order_id(world, i), merchant_id=s.merchant_id,
                         store_id=s.store_id, origin='synthetic') for i, s in enumerate(world.sales)])
    meta = dict(schema=VERSION, seed=seed, split=split, as_of=config['as_of'], period_start=config['period_start'],
                period_end=config['period_end'], package_digest=exporter.package_digest(target / 'package'),
                hypotheses=oracle.HYPOTHESES, source_mode='synthetic')
    if split == 'demo':
        exporter.write_package(target / 'followup/package', render(injectors.late_credit_arrives(world)))
        meta['followup_digest'] = exporter.package_digest(target / 'followup/package')
    exporter.write_json(context / 'meta.json', meta)

    orders = [oracle.expected_order(world, i) for i in range(len(world.sales))]
    exporter.write_jsonl(labels / 'expected_obligations.jsonl', orders)
    exporter.write_jsonl(labels / 'mutation_log.jsonl', world.mutations)
    causes = defaultdict(list)
    for row in world.mutations:
        if row['order_id']:
            causes[row['order_id']].append(row['kind'])
    exporter.write_jsonl(labels / 'rca_ground_truth.jsonl', [dict(order_id=k, causes=v) for k, v in sorted(causes.items())])
    exporter.write_jsonl(labels / 'required_evidence.jsonl', oracle.required_evidence(world, catalog))
    exporter.write_jsonl(labels / 'affected_cases.jsonl', oracle.affected(world))
    exporter.write_jsonl(labels / 'policy_ground_truth.jsonl', [oracle.approved_rule(config)])
    exporter.write_jsonl(labels / 'rule_mutations.jsonl', oracle.rule_mutations(config))
    exporter.write_json(labels / 'cashflow.json', {p['merchant_id']: oracle.cashflow(world, p['merchant_id'])
                                                   for p in world.merchants})


def _swap(source: Path, target: Path) -> None:
    """Publish a finished directory. Only a directory this builder wrote is ever replaced."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if not (target / 'BUILD.json').is_file():
            raise ValueError(f'{target} was not written by this builder')
        old = target.with_name(f'.{target.name}.old')
        if old.exists():
            shutil.rmtree(old)
        target.rename(old)
        source.rename(target)
        shutil.rmtree(old)
    else:
        source.rename(target)


def build(seed: int = 44, split: str = 'demo', base: Path | None = None, config_path: Path = CONFIG) -> Path:
    if split not in SPLITS:
        raise ValueError('unknown split')
    base = Path(base) if base else ROOT / 'var'
    config = json.loads(config_path.read_text(encoding='utf-8'))
    fingerprint = hashlib.sha256(json.dumps([VERSION, seed, split, config], sort_keys=True).encode()).hexdigest()
    target, labels = output_root(base, seed, split), label_root(base, seed, split)
    marker = target / 'BUILD.json'
    if marker.is_file() and json.loads(marker.read_text(encoding='utf-8'))['config_digest'] != fingerprint:
        raise ValueError(f'{target} holds another configuration. Move it away before building.')
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base, prefix='.vnpt-') as work:
        data, answers = Path(work) / 'data', Path(work) / 'labels'
        write_split(data, answers, config, seed, split)
        body = dict(config_digest=fingerprint, content_digest=exporter.tree_digest(data), seed=seed, split=split, version=VERSION)
        exporter.write_json(data / 'BUILD.json', body)
        exporter.write_json(answers / 'BUILD.json', dict(body, content_digest=exporter.tree_digest(answers)))
        _swap(data, target)
        _swap(answers, labels)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=44)
    parser.add_argument('--split', choices=SPLITS, default='demo')
    parser.add_argument('--base', type=Path, help='Output base directory, var/ by default')
    args = parser.parse_args()
    try:
        target = build(args.seed, args.split, args.base)
    except ValueError as exc:
        print(f'[build] {exc}', file=sys.stderr)
        return 1
    body = json.loads((target / 'BUILD.json').read_text(encoding='utf-8'))
    print(f"[build] {args.split} seed {args.seed}: {target} {body['content_digest'][:12]}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
