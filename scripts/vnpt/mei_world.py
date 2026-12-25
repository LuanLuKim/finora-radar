"""Complaints with two debit notices, the records behind them and the right answer. Nothing under src/ is imported here.

python -B -m scripts.vnpt.mei_world      # write the demo and the history of verified cases to datasets/vnpt/
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .population import rng_for

VN = timezone(timedelta(hours=7))
KINDS = ('NOTICE_REPEATED', 'DOUBLE_CHARGE', 'TWO_OBLIGATIONS', 'REVERSED')
SOURCES = ('LEDGER', 'BANK', 'REVERSALS', 'ALLOCATION', 'INVOICES')
# Assumed chance that a source is usable. ALLOCATION has two values: first days of the month, rest of the month.
WORLDS = {
    'theo_cong': {'P01': dict(LEDGER=.95, BANK=.95, REVERSALS=.97, ALLOCATION=(.25, .9), INVOICES=.85),
                  'P02': dict(LEDGER=.5, BANK=.95, REVERSALS=.97, ALLOCATION=(.5, .55), INVOICES=.9),
                  'P03': dict(LEDGER=.95, BANK=.9, REVERSALS=.97, ALLOCATION=(.85, .9), INVOICES=.3)},
    'dong_deu': {p: dict(LEDGER=.8, BANK=.9, REVERSALS=.95, ALLOCATION=(.7, .7), INVOICES=.7) for p in ('P01', 'P02', 'P03')},
}
WORLDS['doi_nguon'] = {'P01': WORLDS['theo_cong']['P03'], 'P02': dict(WORLDS['theo_cong']['P01'], ALLOCATION=(.2, .2)),
                       'P03': WORLDS['theo_cong']['P02']}
# The history shown on the web: P03 was learned while its allocation table was late, then P03 fixed that and its invoice register got worse.
CHANGED = [dict(WORLDS['theo_cong'], P03=dict(WORLDS['theo_cong']['P03'], ALLOCATION=table, INVOICES=bills))
           for table, bills in (((.85, .3), .9), ((.85, .95), .6))]
MIX = {'P01': (.45, .2, .25, .1), 'P02': (.2, .4, .15, .25), 'P03': (.3, .15, .45, .1)}
# Assumed: how customers put it when one bill was paid, and when two were. The rest does not say. Two in ten are simply mistaken.
SAYS = {False: (.55, .05), True: (.25, .30)}
WRONG_TABLE = .03                     # the allocation is of the right period and still wrong


def make(name: str, seed: int, count: int, split: str, world: dict | None = None) -> list[dict]:
    """Each case: complaint, rows the product may load, truth. The truth stays with the scorer."""
    rng, world, out = rng_for(seed, 'mei', name, split), world or WORLDS[name], []
    for number in range(count):
        partner = rng.choice(sorted(world))
        kind = rng.choices(KINDS, MIX[partner])[0]
        early = rng.random() < .35
        at = datetime(2026, rng.randrange(1, 12), rng.randrange(1, 6) if early else rng.randrange(6, 28), rng.randrange(7, 22),
                      rng.randrange(60), rng.randrange(50), tzinfo=VN)
        times = (at, at + timedelta(seconds=rng.randrange(2, 9)))
        cid = f'{split[:1].upper()}{seed}-{number:04d}'
        ok = {s: rng.random() < (world[partner][s][0 if early else 1] if s == 'ALLOCATION' else world[partner][s]) for s in SOURCES}
        wrong = kind in KINDS[1:3] and rng.random() < WRONG_TABLE
        out.append(case(cid, f'M-{split}-{number % 7}', partner, kind, times, rng.randrange(5, 200) * 10_000, ok, wrong=wrong,
                        partial=kind == 'DOUBLE_CHARGE' and rng.random() < .15, noise=rng.random() < .25))
    return out


def case(cid: str, mid: str, partner: str, kind: str, times: tuple, amount: int, ok: dict, *, wrong=False, partial=False, noise=False,
         conflict=False, resolve=None, title='', late=('ALLOCATION',), words='') -> dict:
    """``wrong`` damages the allocation table. ``resolve`` is the later moment at which the tables in ``late`` arrive, or are corrected."""
    account, opened = f'ACC-{cid}', times[1] + timedelta(hours=20)
    now, month = opened + timedelta(days=1), times[0].strftime('%Y-%m')
    before = (times[0].replace(day=1) - timedelta(days=1)).strftime('%Y-%m')
    txns = [f'TX-{cid}-1'] if kind == 'NOTICE_REPEATED' else [f'TX-{cid}-1', f'TX-{cid}-2']
    rows = []

    def add(table, key, known, replaced_by=None, **fields):
        rows.append(dict(kind=table, key=f'{cid}/{key}', source_id=f'{table}:{cid}/{key}', available_at=known.isoformat(),
                         replaced_by=f'{cid}/{replaced_by}' if replaced_by else None, merchant_id=mid, fields=fields))

    for source in SOURCES:
        arrives = resolve and source in late
        usable = ok[source] or arrives
        known = resolve if arrives and not ok[source] else opened
        if source == 'ALLOCATION':
            add('mei_state', 'STATE-ALLOCATION-OLD', opened, source=f'{source}:{partner}', case=cid, synced_to=now.isoformat(), period=before)
            if usable:
                add('mei_state', 'STATE-ALLOCATION', known, source=f'{source}:{partner}', case=cid, synced_to=now.isoformat(), period=month)
        else:
            add('mei_state', f'STATE-{source}', opened, source=f'{source}:{partner}', case=cid, period=month,
                synced_to=(now if ok[source] else times[0]).isoformat())
            if arrives and not ok[source]:
                add('mei_state', f'STATE-{source}-LATE', known, source=f'{source}:{partner}', case=cid, period=month, synced_to=resolve.isoformat())
    for i, txn in enumerate(txns):
        # A source that is behind shows only what it had: the second entry is not there yet.
        if ok['LEDGER'] or i == 0:
            add('mei_ledger', f'LEDGER-{i + 1}', opened, account=account, txn_id=txn, amount_vnd=amount, at=times[i].isoformat(), status='completed')
        if ok['BANK'] or i == 0:
            add('mei_bank', f'BANK-{i + 1}', opened, account=account, txn_id=txn, amount_vnd=amount, at=times[i].isoformat(), status='completed')
        bill = 1 if kind in ('NOTICE_REPEATED', 'DOUBLE_CHARGE', 'REVERSED') else i + 1
        shown = bill if not wrong else (1 if kind == 'TWO_OBLIGATIONS' else i + 1)
        if ok['ALLOCATION'] or resolve:
            fixed = resolve and ok['ALLOCATION'] and wrong        # a correction published later
            add('mei_allocation', f'ALLOCATION-{i + 1}', opened if ok['ALLOCATION'] else resolve, f'ALLOCATION-{i + 1}-FIX' if fixed else None,
                txn_id=txn, invoice_id=f'HD-{cid}-{shown}', period=month)
            if fixed:
                add('mei_allocation', f'ALLOCATION-{i + 1}-FIX', resolve, txn_id=txn, invoice_id=f'HD-{cid}-{bill}', period=month)
        if ok['INVOICES'] or (resolve and 'INVOICES' in late):
            other = 1 if conflict else bill
            add('mei_invoices', f'INVOICE-{i + 1}', opened if ok['INVOICES'] else resolve, txn_id=txn, invoice_id=f'HD-{cid}-{other}', obligation_id=f'NV-{cid}-{other}')
    back = amount if kind == 'REVERSED' else amount // 2 if partial else 0
    if back and ok['REVERSALS']:
        add('mei_reversals', 'REVERSAL-1', opened, txn_id=txns[1], amount_vnd=back)
    if noise:
        add('mei_ledger', 'LEDGER-OTHER', opened, account=account, txn_id=f'TX-{cid}-9', amount_vnd=amount,
            at=(times[0] - timedelta(hours=3)).isoformat(), status='completed')
    complaint = dict(case_id=cid, merchant_id=mid, account=account, amount_vnd=amount, partner_id=partner, opened_at=opened.isoformat(),
                     channel='VI', as_of=now.isoformat(), notices=[[f'TB-{cid}-{i + 1}', t.isoformat(), None] for i, t in enumerate(times)])
    if resolve:
        complaint['later'] = (resolve + timedelta(minutes=1)).isoformat()
    if title:
        complaint['title'] = title
    if words:
        complaint['words'] = words
    charges = ok['LEDGER'] or ok['BANK']
    links = ok['ALLOCATION'] or ok['INVOICES']
    solvable = charges and (kind == 'NOTICE_REPEATED' or (ok['REVERSALS'] and (kind == 'REVERSED' or links)))
    refund = (amount - back) if kind == 'DOUBLE_CHARGE' else 0
    return dict(complaint=complaint, rows=rows, truth=dict(verdict=kind, solvable=bool(solvable), review_refund_vnd=refund, usable=ok,
                                                           wrong_table=wrong))


def demo() -> list[dict]:
    """The same two notices, 500.000 đồng three seconds apart: nine different worlds, then two groups with one shared cause each."""
    at = datetime(2026, 11, 18, 10, 0, 0, tzinfo=VN)
    times, every, later = (at, at + timedelta(seconds=3)), dict.fromkeys(SOURCES, True), datetime(2026, 11, 25, 9, 0, tzinfo=VN)
    build = lambda n, kind, partner='P01', ok=None, **more: case(f'KN-{n}', 'MCH-951', partner, kind, times, 500_000, {**every, **(ok or {})},
        title='Một hóa đơn, hai thông báo trừ tiền', **more)
    clash = build('09', 'NOTICE_REPEATED')              # the second notice names an entry that the ledger does not have
    clash['complaint']['notices'][1][2] = 'TX-KN-09-2'
    return [build('01', 'NOTICE_REPEATED'), build('02', 'DOUBLE_CHARGE'), build('03', 'TWO_OBLIGATIONS'), build('04', 'REVERSED'),
            build('05', 'DOUBLE_CHARGE', ok=dict(ALLOCATION=False, INVOICES=False), resolve=later),
            build('06', 'TWO_OBLIGATIONS', 'P02', ok=dict(LEDGER=False)),
            build('07', 'TWO_OBLIGATIONS', 'P03'), build('08', 'DOUBLE_CHARGE', 'P03', wrong=True, resolve=later), clash,
            *late_partner(build, later), *renamed_references(build), *one_table(times, every, later)]


def late_partner(build, later) -> list[dict]:
    """P04: the ledger is behind for everybody, and the tables of the month are not there yet."""
    return [build(n, kind, 'P04', ok=dict(LEDGER=False, ALLOCATION=False, INVOICES=False), resolve=later) for n, kind in
            (('10', 'DOUBLE_CHARGE'), ('11', 'TWO_OBLIGATIONS'), ('12', 'DOUBLE_CHARGE'), ('13', 'TWO_OBLIGATIONS'))]


def renamed_references(build) -> list[dict]:
    """P05 began to print VQ- before the reference on its notices. Its records kept the old form."""
    out = [build(n, kind, 'P05') for n, kind in (('14', 'NOTICE_REPEATED'), ('15', 'DOUBLE_CHARGE'), ('16', 'TWO_OBLIGATIONS'))]
    for c in out:
        cid = c['complaint']['case_id']
        for i, notice in enumerate(c['complaint']['notices'], 1):
            notice[2] = f"VQ-TX-{cid}-{1 if c['truth']['verdict'] == 'NOTICE_REPEATED' else i}"
    return out


def one_table(times, every, later) -> list[dict]:
    """One table is not enough: a large amount with a wrong table, a second table that comes late, and a customer whose words disagree."""
    build = lambda n, amount, ok=None, partner='P01', **more: case(f'KN-{n}', 'MCH-951', partner, 'DOUBLE_CHARGE', times, amount, {**every, **(ok or {})},
        title='Một hóa đơn, hai thông báo trừ tiền', **more)
    return [build('17', 1_500_000, wrong=True), build('18', 1_500_000, dict(INVOICES=False), resolve=later, late=('INVOICES',)),
            build('19', 500_000, dict(INVOICES=False), partner='P02', wrong=True, resolve=later, late=('INVOICES',), words='Tôi chỉ đặt một đơn duy nhất, app báo lỗi nên bấm lại, giờ thấy trừ hai lần.')]


def said(seed: int, item: dict) -> str | None:
    draw, (one, two) = rng_for(seed, 'mei-words', item['complaint']['case_id'], '').random(), SAYS[item['truth']['verdict'] == 'TWO_OBLIGATIONS']
    return 'ONE' if draw < one else 'TWO' if draw < one + two else None


def receipt() -> tuple[str, bytes]:
    """A made-up receipt for KN-05, as text and as a clean picture."""
    from .ocr_bench import FONTS, scan
    text = ('BIÊN NHẬN THANH TOÁN\n\nVí mô phỏng, không phải chứng từ thật\nSố tiền: 500.000 đ\nThời gian: 10:00:03 18/11/2026\n'
            'Mã giao dịch: TX-KN-05-2\nTrạng thái: Đã trừ tiền')
    return text, scan(text, FONTS[1], 'clean', rng_for(7, 'receipt'))


def main() -> int:
    folder = Path(__file__).resolve().parents[2] / 'datasets/vnpt'
    write = lambda name, body: (folder / name).write_text(json.dumps(body, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    # The demo file holds no answer. The history holds the verdict because those cases are already verified.
    write('mei-demo.json', [dict(complaint=c['complaint'], rows=c['rows']) for c in demo()])
    text, picture = receipt()
    (folder / 'bien-nhan-KN-05.txt').write_text(text + '\n', encoding='utf-8')
    (folder / 'bien-nhan-KN-05.png').write_bytes(picture)
    history = [(use, c) for use, count, world in zip(('learn', 'shadow'), (200, 100), CHANGED) for c in make('demo', 7, count, use, world)]
    write('mei-history.json', [dict(complaint=c['complaint'], rows=c['rows'], verified=c['truth']['verdict'],
                                    use=use, says=said(7, c)) for use, c in history])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
