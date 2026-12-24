"""Compare Radar with two common ways of matching a shop file to a gateway file, on several generated holdout sets.

python -B -m scripts.vnpt.compare --out var/vnpt/compare.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .build import ROOT, build
from . import oracle

from backend.financial_intelligence import change_impact                     # noqa: E402
from backend.policy_catalog.reference_rule import validate                   # noqa: E402

NAMES = {'exact_code': 'Dò đúng mã tham chiếu', 'amount_day': 'Dò theo số tiền và ngày', 'radar': 'Radar với luật đã xác nhận'}


def owner(row_id: str) -> str:
    """The generator numbers a gateway row after its order: PSP-710001-1 belongs to ORD-710001."""
    return 'ORD-' + row_id.split('-')[1]


def score(rows: list[change_impact.RefRow], rule) -> dict[str, Counter]:
    index = change_impact.build_index(rows)
    partner, known = [r for r in rows if r.side == 'partner'], defaultdict(int)
    for row in partner:
        known[owner(row.row_id)] += 1
    out = {name: Counter() for name in NAMES}
    for order, own in index.by_order.items():
        if not known[order]:
            continue                                          # the gateway has not reported this sale yet
        same = sorted((r for r in partner if r.amount_vnd == own.amount_vnd and r.day == own.day), key=lambda r: r.row_id)
        picks = {'amount_day': same[0].row_id if same else None}
        for name, used in (('exact_code', None), ('radar', rule)):
            found = change_impact.decide(index, order, used)
            picks[name] = found.pair[0] if found.status == change_impact.PAIRED else None
        for name, pick in picks.items():
            out[name]['held' if pick is None else 'right' if owner(pick) == order else 'wrong'] += 1
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, nargs='+', default=list(range(44, 54)))
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    config = json.loads((ROOT / 'datasets/vnpt/demo.json').read_text(encoding='utf-8'))
    rule = validate({**oracle.approved_rule(config), 'source_ref': 'notice', 'excerpt': 'notice', 'version': 'compare'})
    total = {name: Counter() for name in NAMES}
    with TemporaryDirectory() as folder:
        for seed in args.seeds:
            root = build(seed, 'holdout', Path(folder))
            cut = datetime.fromisoformat(json.loads((root / 'context/meta.json').read_text(encoding='utf-8'))['as_of'])
            shops = defaultdict(list)
            for line in (root / 'context/reference_events.jsonl').read_text(encoding='utf-8').splitlines():
                raw = json.loads(line)
                if datetime.fromisoformat(raw['available_at']) <= cut:
                    shops[raw['merchant_id']].append(change_impact.RefRow.from_dict(raw))
            for rows in shops.values():
                for name, found in score(rows, rule).items():
                    total[name].update(found)
    report = dict(source='synthetic', split='holdout', seeds=args.seeds, methods={name: dict(
        label=NAMES[name], orders=sum(c.values()), right=c['right'], wrong=c['wrong'], held_for_a_person=c['held']) for name, c in total.items()},
        limits=['Dữ liệu tự sinh. Tỷ lệ đổi mã do nhóm đặt nên không phải tỷ lệ ngoài thực tế.',
                'Chưa đo thời gian điều tra của người dùng.'])
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + '\n', encoding='utf-8')
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
