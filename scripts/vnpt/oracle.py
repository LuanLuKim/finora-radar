"""Answers derived from the recorded facts and the mutation log. Nothing under src/ is imported here on purpose."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from itertools import combinations

from .population import GRACE_DAYS, World, fee_of, order_id, payout_day, plus_working, rng_for

HYPOTHESES = {
    'NOT_SENT': 'Đối tác ghi đã chi nhưng lệnh chưa được gửi',
    'FILE_GAP': 'Tiền đã về, sao kê đang có bị thiếu dòng',
    'OTHER_ACCOUNT': 'Tiền được gửi tới tài khoản khác',
    'RETURNED': 'Ngân hàng đã trả lại lệnh chuyển',
}
# kind -> title, source, cost in simulated units, mandatory, restricted, outcome under each hypothesis
DOCUMENTS = {
    'PAYOUT_ADVICE': ('Xác nhận lệnh chi của đối tác', 'partner', 1, False, False,
                      dict(NOT_SENT='no_order', FILE_GAP='order', OTHER_ACCOUNT='order', RETURNED='order')),
    'PAYOUT_ADVICE_COPY': ('Bản chụp xác nhận lệnh chi', 'partner', 1, False, False,
                           dict(NOT_SENT='no_order', FILE_GAP='order', OTHER_ACCOUNT='order', RETURNED='order')),
    'STATEMENT_REEXPORT': ('Sao kê xuất lại của ngày nhận tiền', 'bank', 2, True, False,
                           dict(NOT_SENT='no_credit', FILE_GAP='credit', OTHER_ACCOUNT='no_credit', RETURNED='no_credit')),
    'BANK_TRACE': ('Tra soát liên ngân hàng', 'bank_trace', 4, False, False,
                   dict(NOT_SENT='not_found', FILE_GAP='credited_here', OTHER_ACCOUNT='credited_elsewhere', RETURNED='returned')),
    'PARTNER_LEDGER': ('Sổ nội bộ của đối tác', 'partner_ledger', 1, False, True,
                       dict(NOT_SENT='unpaid', FILE_GAP='paid', OTHER_ACCOUNT='paid', RETURNED='unpaid')),
}

# What each document says, in the words a person would read.
CONTENT = {
    'no_order': 'Không có lệnh chi nào cho lô này.', 'order': 'Có lệnh chi cho lô này, trạng thái đã gửi ngân hàng.',
    'no_credit': 'Sao kê xuất lại vẫn không có khoản ghi Có của lô.', 'credit': 'Sao kê xuất lại có khoản ghi Có đúng số tiền của lô.',
    'not_found': 'Không tìm thấy lệnh chuyển nào của lô.', 'credited_here': 'Lệnh đã ghi Có vào đúng tài khoản cửa hàng.',
    'credited_elsewhere': 'Lệnh đã ghi Có vào một tài khoản khác, không phải tài khoản cửa hàng.',
    'returned': 'Ngân hàng nhận đã trả lại lệnh cho bên gửi.', 'unpaid': 'Sổ đối tác ghi chưa chi.', 'paid': 'Sổ đối tác ghi đã chi.',
}


def visible(world: World, index: int) -> bool:
    """The partner reports a sale the next morning. A later row does not exist yet at the cut-off."""
    seen = (world.sales[index].at + timedelta(days=1)).replace(hour=6, minute=0)
    return seen <= datetime.fromisoformat(world.config['as_of'])


def expected_order(world: World, index: int) -> dict:
    """Independent arithmetic for one order. Mirrors the business definition, not the product code."""
    sale, as_of = world.sales[index], datetime.fromisoformat(world.config['as_of']).date()
    fee = fee_of(sale)
    row = dict(order_id=order_id(world, index), merchant_id=sale.merchant_id, store_id=sale.store_id, gross=sale.amount,
               fee=fee, refund=sale.refund, received=0, pending=0, outstanding=0, unverified=0, customer_payable=0)
    net, due = sale.amount - fee - sale.refund, payout_day(sale.at)
    if due > as_of or (not sale.settled and plus_working(due, GRACE_DAYS) >= as_of):
        row['pending'] = net
    elif not sale.settled:
        row['outstanding'] = net
    elif not sale.credited:
        row['unverified'] = net
    else:
        row['received'], row['outstanding'] = net - sale.extra_fee, sale.extra_fee
        row['customer_payable'] = sale.amount * (sale.captures - 1)
    return row


def cashflow(world: World, merchant: str) -> dict:
    rows = [expected_order(world, i) for i, s in enumerate(world.sales) if s.merchant_id == merchant]
    total = lambda name: sum(row[name] for row in rows)
    return dict(gross_order_vnd=total('gross'), valid_fee_vnd=total('fee'), valid_refund_vnd=total('refund'),
                expected_net_vnd=total('gross') - total('fee') - total('refund'), verified_received_vnd=total('received'),
                pending_vnd=total('pending'), outstanding_vnd=total('outstanding'), unverified_vnd=total('unverified'),
                confirmed_loss_vnd=None)


def approved_rule(config: dict) -> dict:
    change = config['code_change']
    return dict(kind='strip_prefix_once', partner_id=config['partner']['id'], rail=change['rail'], prefix=change['prefix'],
                effective_from=change['effective_from'], effective_to=None, recorded_at=change['announced_at'])


def affected(world: World) -> list[dict]:
    """Orders whose reference pairs only after the announced rule, among rows visible at the cut-off."""
    rule = approved_rule(world.config)
    start = date.fromisoformat(rule['effective_from'])
    out = []
    for index, sale in enumerate(world.sales):
        if sale.rail == rule['rail'] and sale.at.date() >= start and sale.partner_code == rule['prefix'] + sale.code \
                and visible(world, index):
            out.append(dict(order_id=order_id(world, index), merchant_id=sale.merchant_id, before='UNPAIRED', after='PAIRED'))
    return out


def truth_for(world: World, batch: str) -> str:
    if world.split == 'demo':
        return 'FILE_GAP'
    return rng_for(world.seed, world.split, batch, 'truth').choice(sorted(HYPOTHESES))


def evidence_rows(world: World, tables: dict) -> list[dict]:
    credited = {row['end_to_end_id'] for row in tables['bank_statement']}
    rows = []
    for batch in tables['settlements']:
        if batch['bank_reference'] in credited:
            continue
        truth = truth_for(world, batch['settlement_id'])
        for kind, (title, source, cost, mandatory, restricted, outcomes) in DOCUMENTS.items():
            rows.append(dict(evidence_id=f"EV-{batch['settlement_id'][4:]}-{len(rows) % len(DOCUMENTS) + 1}",
                merchant_id=batch['merchant_id'], batch_id=batch['settlement_id'], kind=kind, title=title,
                source_id=f"{source}:{batch['settlement_id']}", cost_units=cost, mandatory=mandatory,
                restricted=restricted, separates=outcomes, reads_as=outcomes[truth],
                content=CONTENT[outcomes[truth]], origin='synthetic'))
    return rows


def required_evidence(world: World, catalog: list[dict]) -> list[dict]:
    batches = defaultdict(list)
    for row in catalog:
        if not row['restricted']:
            batches[row['merchant_id'], row['batch_id']].append(row)
    out = []
    for (mid, batch), docs in sorted(batches.items()):
        truth, enough = truth_for(world, batch), []
        for size in range(1, len(docs) + 1):
            for group in combinations(docs, size):
                left = {h for h in HYPOTHESES if all(d['separates'][h] == d['separates'][truth] for d in group)}
                has_all = all(d in group for d in docs if d['mandatory'])
                ids = {d['evidence_id'] for d in group}
                if left == {truth} and has_all and not any(set(e['evidence_ids']) < ids for e in enough):
                    enough.append(dict(evidence_ids=sorted(ids), cost_units=sum(d['cost_units'] for d in group)))
        out.append(dict(merchant_id=mid, batch_id=batch, cause=truth, sufficient_sets=enough,
                        minimum_cost=min((e['cost_units'] for e in enough), default=None)))
    return out


def rule_mutations(config: dict) -> list[dict]:
    """Wrong rules, each with the reason it is wrong, and correct ones that must not be blocked."""
    good = dict(prefix=config['code_change']['prefix'], partner_id=config['partner']['id'], rail=config['code_change']['rail'],
                effective_from=config['code_change']['effective_from'], effective_to=None, strips=1, on_ambiguous='hold')
    wrong = [
        ('M01', 'any rail', dict(rail=None)), ('M02', 'any partner', dict(partner_id=None)),
        ('M03', 'starts one day early', dict(effective_from='2026-09-30')),
        ('M04', 'starts one day late', dict(effective_from='2026-10-02')),
        ('M05', 'strips twice', dict(strips=2)), ('M06', 'picks the first of several', dict(on_ambiguous='first')),
        ('M07', 'no start date', dict(effective_from=None)), ('M08', 'ends too early', dict(effective_to='2026-11-30')),
        ('M09', 'wrong rail', dict(rail='CARD')), ('M10', 'any rail and any partner', dict(rail=None, partner_id=None)),
        ('M11', 'strips three times', dict(strips=3)), ('M12', 'shorter prefix', dict(prefix='QR')),
    ]
    return [dict(mutant_id=code, valid=False, reason=why, candidate={**good, **delta}) for code, why, delta in wrong] + [
        dict(mutant_id='G01', valid=True, reason='exact scope', candidate=good),
        dict(mutant_id='G02', valid=True, reason='same scope, explicit far end date',
             candidate={**good, 'effective_to': '2099-12-31'}, approved_effective_to='2099-12-31')]


def violates(rows: list[dict], approved: dict, candidate: dict) -> bool:
    """Judge a counterexample without the product's checker: does the candidate treat a partner row wrongly?"""
    def in_scope(rule, row):
        return all(rule[k] is None or rule[k] == row[k] for k in ('partner_id', 'rail')) and (
            (rule['effective_from'] is None or rule['effective_from'] <= row['day'])
            and (rule['effective_to'] is None or row['day'] <= rule['effective_to']))

    def reading(rule, row, times):
        code = row['code']
        while times and in_scope(rule, row) and code.startswith(rule['prefix']) and code != rule['prefix']:
            code, times = code[len(rule['prefix']):], times - 1
        return code

    partner = [row for row in rows if row['side'] == 'partner']
    internal = [row for row in rows if row['side'] == 'internal']
    if any(reading(candidate, row, candidate['strips']) != reading(approved, row, 1) for row in partner):
        return True
    keys = [(r['partner_id'], r['rail'], reading(approved, r, 1)) for r in partner]
    own = [(r['partner_id'], r['rail'], r['code']) for r in internal]
    contested = any(own.count(k) and (keys.count(k) > 1 or (keys.count(k) and own.count(k) > 1)) for k in set(keys))
    return contested and candidate['on_ambiguous'] == 'first'
