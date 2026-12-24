"""Damage to the evidence of a known world, and the status each conclusion should then have.

The answers come from the world and the list of faults. Nothing under src/ is imported here on purpose.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime, timedelta

from .population import CARD_BPS, CUTOFF, HOLIDAYS, World, card_version, order_id, payout_day, rng_for, working

# fault on one paid batch -> status of "the shop received the money of this order"
BATCH_FAULTS = {'credit_withdrawn': 'SUPPORTED', 'credit_late': 'SUPPORTED', 'credit_of_other_shop': 'SUPPORTED',
                'credit_restricted': 'SUPPORTED', 'statement_unavailable': 'UNAVAILABLE', 'credit_reversed': 'INSUFFICIENT',
                'credit_twice': 'CONFLICTING', 'line_lost': 'SUPPORTED', 'credit_copied': 'VERIFIED', 'batch_corrected': 'VERIFIED'}


def _batches(world: World, tables: dict) -> dict:
    owner = {p['provider_txn_id']: p['order_id'] for p in tables['payments']}
    orders, credited = defaultdict(set), {row['end_to_end_id'] for row in tables['bank_statement']}
    for line in tables['settlement_lines']:
        orders[line['settlement_id']].add(owner[line['provider_txn_id']])
    return {row['settlement_id']: dict(row, orders=sorted(orders[row['settlement_id']])) for row in tables['settlements']
            if row['bank_reference'] in credited}


def choose(world: World, tables: dict, share: float = .4) -> list[dict]:
    """At most one fault per batch, and for some shops a second fee addendum and a lost refund record."""
    rng, out = rng_for(world.seed, world.split, 'evidence'), []
    for sid, batch in sorted(_batches(world, tables).items()):
        if rng.random() < share:
            out.append(dict(kind=rng.choice(sorted(BATCH_FAULTS)), merchant_id=batch['merchant_id'], batch=sid,
                            ref=batch['bank_reference'], day=batch['settlement_date'], victim=rng.choice(batch['orders'])))
    for plan in world.merchants:
        mid = plan['merchant_id']
        if rng.random() < .5:
            out.append(dict(kind='second_addendum', merchant_id=mid, start=(date(2026, 9, 10) + timedelta(days=rng.randrange(70))).isoformat()))
        if rng.random() < .5 and tables['refunds']:
            out.append(dict(kind='refund_record_lost', merchant_id=mid))
    return out


def damage(rows: list, fault: dict, as_of: str) -> list:
    """Apply one fault to product rows. ``replace`` keeps this module free of product imports."""
    kind, mid, out = fault['kind'], fault['merchant_id'], []
    mine = lambda r, name: r.merchant_id == mid and r.kind == name
    for row in rows:
        if mine(row, 'bank_statement') and row.fields['end_to_end_id'] == fault.get('ref'):
            other = replace(row, key=row.key + '-X')
            if kind in ('credit_withdrawn', 'statement_unavailable'):
                if kind == 'statement_unavailable':
                    out.append(replace(row, kind='source_gaps', key='GAP-' + row.key, fields=dict(source='bank:' + fault['day'])))
                continue
            if kind == 'credit_late':
                row = replace(row, available_at=(datetime.fromisoformat(as_of) + timedelta(days=1)).isoformat())
            elif kind == 'credit_of_other_shop':
                row = replace(row, merchant_id='MCH-OTHER')
            elif kind == 'credit_restricted':
                row = replace(row, permitted=False)
            elif kind == 'credit_reversed':
                out.append(replace(other, source_id=other.source_id + '-X', fields={**row.fields, 'amount_vnd': -row.fields['amount_vnd']}))
            elif kind == 'credit_twice':
                out.append(replace(other, source_id=other.source_id + '-X'))
            elif kind == 'credit_copied':
                out.append(other)
        elif kind == 'batch_corrected' and mine(row, 'settlements') and row.key == fault['batch']:
            out.append(replace(row, key=row.key + '-OLD', replaced_by=row.key, source_id=row.source_id + '-OLD',
                               fields={**row.fields, 'net_vnd': row.fields['net_vnd'] - 1000}))
        elif kind == 'line_lost' and row.merchant_id == mid and row.kind == 'settlement_lines' \
                and row.fields['line_type'] == 'sale' and row.fields['provider_txn_id'].endswith(fault['victim'][4:] + '0'):
            continue
        elif kind == 'refund_record_lost' and mine(row, 'refunds'):
            continue
        out.append(row)
    if kind == 'second_addendum':
        base = next(r for r in rows if mine(r, 'contracts') and r.fields['method_code'] == 'CARD')
        out.append(replace(base, key='ADDENDUM-2', source_id='contracts:ADDENDUM-2', fields={
            **base.fields, 'percent_bps': 195, 'effective_from': fault['start'], 'effective_to': None}))
    return out


def expected(world: World, tables: dict, faults: list[dict]) -> dict[str, dict]:
    hit, as_of = {}, datetime.fromisoformat(world.config['as_of'])
    batches = _batches(world, tables)
    for fault in faults:
        for oid in batches[fault['batch']]['orders'] if 'batch' in fault else ():
            hit[oid] = fault
    addendum = {f['merchant_id']: date.fromisoformat(f['start']) for f in faults if f['kind'] == 'second_addendum'}
    # A day without a statement hides every credit of that day, whichever batch the fault was drawn for.
    dark = {(f['merchant_id'], f['day']) for f in faults if f['kind'] == 'statement_unavailable'}
    lost = {f['merchant_id'] for f in faults if f['kind'] == 'refund_record_lost'}
    out = {}
    for index, sale in enumerate(world.sales):
        oid, due = order_id(world, index), payout_day(sale.at)
        if not sale.settled or due > as_of.date():
            received = 'INSUFFICIENT'
        elif not sale.credited:
            received = 'SUPPORTED'
        else:
            fault = hit.get(oid)
            received = BATCH_FAULTS[fault['kind']] if fault else 'VERIFIED'
            only_line = sale.rail != 'CARD' and not sale.extra_fee and not sale.refund
            if fault and fault['kind'] == 'line_lost' and fault['victim'] == oid and only_line:
                received = 'INSUFFICIENT'                                   # nothing links this order to the batch any more
        silent = received == 'SUPPORTED' and (not sale.credited or fault['kind'] != 'line_lost')
        if silent and (sale.merchant_id, due.isoformat()) in dark:
            received = 'UNAVAILABLE'
        start = addendum.get(sale.merchant_id)
        amount = (received == 'VERIFIED' and not sale.extra_fee and sale.captures == 1
                  and not (sale.rail == 'CARD' and start and sale.at.date() >= start)
                  and not (sale.refund and sale.merchant_id in lost))
        out[oid] = dict(merchant_id=sale.merchant_id, received=received, amount_verified=amount)
    return out


# ---------------------------------------------------------------------------------------- independent scenario arithmetic
def terms_result(world: World, merchant: str, rail: str, start: date, bps: int | None, days: int | None) -> dict:
    """Fee, net and payout date of every order under changed terms. ``naive`` counts calendar days instead of working days."""
    out = {}
    for index, sale in enumerate(world.sales):
        if sale.merchant_id != merchant:
            continue
        paid = sale.at + timedelta(minutes=2)                 # the payout clock starts when the payment completes
        day, changed = paid.date(), sale.rail == rail and sale.at.date() >= start
        rate = CARD_BPS[card_version(day)] if sale.rail == 'CARD' else 0
        rate = bps if changed and bps is not None else rate
        wait = days if changed and days is not None else 1
        cents = sale.amount * rate
        fee = cents // 10000 + (cents % 10000 >= 5000)
        due = day
        while not working(due) or (due == day and paid.hour >= CUTOFF):
            due += timedelta(days=1)
        left = wait
        while left:
            due += timedelta(days=1)
            left -= due.weekday() < 5 and due not in HOLIDAYS
        out[order_id(world, index)] = dict(fee=fee, net=sale.amount - fee - sale.refund, due=due, naive=day + timedelta(days=wait))
    return out
