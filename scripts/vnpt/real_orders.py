"""Match a shop file to a gateway file with the order totals of a real shop.

Orders: Online Retail II (Daqing Chen, UCI Machine Learning Repository, 10.24432/C5CG6D, CC BY 4.0). Download the xlsx, then:
  python -B -m scripts.vnpt.real_orders --xlsx online_retail_II.xlsx --orders orders.csv     # once, a few minutes at most
  python -B -m scripts.vnpt.real_orders --orders orders.csv --out var/vnpt/real_orders.json
Only the totals and times are real. The gateway file and the change of its reference code are simulated.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from hashlib import sha256
from pathlib import Path

from .build import ROOT

from backend.financial_intelligence import change_impact                     # noqa: E402
from backend.policy_catalog.reference_rule import validate                   # noqa: E402

VND_PER_POUND, STEP = 33_000, 1_000                # an assumed round rate, then whole thousands as shops price in Vietnam


def _sheet(job: tuple[str, int]) -> dict:
    from openpyxl import load_workbook
    path, number = job
    book = load_workbook(path, read_only=True)
    totals = {}
    for row in book.worksheets[number].iter_rows(min_row=2, values_only=True):
        invoice, quantity, at, price = str(row[0]), row[3], row[4], row[5]
        if invoice.isdigit() and quantity and price and quantity > 0 and price > 0:       # a letter marks a cancellation
            total, first = totals.get(invoice, (0, at))
            totals[invoice] = total + quantity * round(price * 1000), min(first, at)
    return totals


def extract(xlsx: Path, out: Path) -> int:
    with ProcessPoolExecutor(2) as pool:
        first, second = pool.map(_sheet, [(str(xlsx), 0), (str(xlsx), 1)])
    orders = {**first, **second}                      # the two sheets share some days, an invoice counts once
    with out.open('w', newline='', encoding='utf-8') as file:
        writer = csv.writer(file)
        writer.writerow(['invoice', 'at', 'amount_vnd'])
        for invoice, (total, at) in sorted(orders.items()):
            amount = max(STEP, round(total * VND_PER_POUND / 1000 / STEP) * STEP)
            writer.writerow([invoice, at.isoformat(), amount])
    return len(orders)


def lost(invoice: str, percent: int) -> bool:
    return int(sha256(invoice.encode()).hexdigest()[:8], 16) % 100 < percent


def measure(orders: list[dict], missing: int = 0) -> dict:
    """The gateway adds a prefix from the middle of the period on, and ``missing`` percent of its rows never arrive."""
    days = sorted({row['at'][:10] for row in orders})
    change = days[len(days) // 2]
    rows = []
    for row in orders:
        day, code = date.fromisoformat(row['at'][:10]), row['invoice']
        shared = dict(partner_id='P01', rail='CARD', amount_vnd=int(row['amount_vnd']), day=day)
        rows.append(change_impact.RefRow(f'SHOP-{code}', 'internal', code, code=code, **shared))
        if not lost(code, missing):
            rows.append(change_impact.RefRow(f'PSP-{code}', 'partner', None, code=('QR-' if day.isoformat() >= change else '') + code, **shared))
    index = change_impact.build_index(rows)
    rule = validate(dict(kind='strip_prefix_once', partner_id='P01', rail='CARD', prefix='QR-', effective_from=change, effective_to=None,
                         recorded_at=change + 'T00:00:00+07:00', source_ref='notice', excerpt='notice', version='real-orders'))
    same = defaultdict(list)
    for row in rows:
        if row.side == 'partner':
            same[row.day, row.amount_vnd].append(row.row_id)
    out = {name: Counter() for name in ('exact_code', 'amount_day_first', 'amount_day_only_if_single', 'radar')}
    for order, own in index.by_order.items():
        found = sorted(same.get((own.day, own.amount_vnd), ()))
        picks = dict(amount_day_first=found[0] if found else None, amount_day_only_if_single=found[0] if len(found) == 1 else None)
        for name, used in (('exact_code', None), ('radar', rule)):
            got = change_impact.decide(index, order, used)
            picks[name] = got.pair[0] if got.status == change_impact.PAIRED else None
        for name, pick in picks.items():
            out[name]['held' if pick is None else 'right' if pick == f'PSP-{order}' else 'wrong'] += 1
    return dict(gateway_rows_missing_percent=missing, gateway_rows=sum(len(v) for v in same.values()), days=len(days), code_changes_on=change,
                methods={k: {n: v[n] for n in ('right', 'wrong', 'held')} for k, v in out.items()})


def report(orders: list[dict]) -> dict:
    amounts = Counter((row['at'][:10], row['amount_vnd']) for row in orders)
    return dict(source='Online Retail II, UCI, CC BY 4.0', real=['tổng tiền', 'thời điểm đặt hàng'],
                simulated=['tệp cổng thanh toán', 'đổi định dạng mã từ giữa kỳ', 'tỷ giá 33.000 đồng, làm tròn nghìn'],
                orders=len(orders), orders_sharing_amount_and_day=sum(n for n in amounts.values() if n > 1),
                runs=[measure(orders, missing) for missing in (0, 5)],
                limits=['Radar được cho đúng luật đổi mã và mã đơn không trùng, nên đây là trường hợp thuận lợi cho Radar.'])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--xlsx', type=Path)
    parser.add_argument('--orders', type=Path, required=True)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if args.xlsx:
        print(f'[orders] {extract(args.xlsx, args.orders)} orders')
        return 0
    with args.orders.open(encoding='utf-8', newline='') as file:
        text = json.dumps(report(list(csv.DictReader(file))), ensure_ascii=False, indent=1)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + '\n', encoding='utf-8')
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
