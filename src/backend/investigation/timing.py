"""Tell bills of the same amount apart by the minutes between the bill and the money.

Runs on code alone. A bill printed after the money arrived cannot be the one that was paid. A bill that would have
waited longer than any payment this shop has booked on the same channel is set aside. Only when one bill is left for a
credit is it called settled, and even then an accountant confirms it. Needs the clock time of a bank credit, which some
statements do not print; without it nothing here applies.
"""
from __future__ import annotations

from datetime import timedelta
from itertools import permutations

TIMING_VERSION = 'timing-v1'
SLACK = timedelta(minutes=2)     # a customer may scan the shop's code while the bill is still printing
MIN_HISTORY = 20                 # booked payments needed before the shop's own pace says anything
MAX_GROUP = 6
HOW_TO_READ = (
    'Code compared the minute each bill was issued with the minute the money arrived. `settled` names the only bill left for '
    'a credit: propose that link and cite `transaction_at` of the credit and `initiated_at` of the payment, unless wording, '
    'a person or a ticket points to another order. When `settled` is null, time alone does not decide, but it still rules out: a bill marked `before_bill` or '
    '`slower_than_ever` is not the one. If wording narrows the bills to several and only one of them `fits`, propose it. '
    'Otherwise leave the money open. Never choose the nearest bill yourself.')


def before_bill(credit, payment) -> bool:
    """Money cannot pay a bill nobody had issued. Without a clock time, one day is left for a bank date that lags."""
    issued, paid = payment.get('initiated_at'), credit.get('transaction_at')
    if not issued:
        return False
    return paid < issued - SLACK if paid else credit.get('booking_date') < issued.date() - timedelta(days=1)


def _minutes(credit, payment) -> int:
    return round((credit.get('transaction_at') - payment.get('initiated_at')).total_seconds() / 60)


def pace(index) -> dict[str, dict]:
    """How long customers of this shop took to pay a bill by transfer, per channel, from payments already booked."""
    seen: dict[str, list[int]] = {}
    for credit, payment in index.bank_payment.items():
        line, sale = index.bank_lines[credit], index.payments.get(payment)
        if sale is not None and line.get('transaction_at') and sale.get('initiated_at') and sale.get('method_code') == 'TRANSFER':
            seen.setdefault(sale.get('channel_code'), []).append(max(_minutes(line, sale), 0))
    return {channel: dict(payments=len(rows), slowest=max(rows)) for channel, rows in seen.items() if len(rows) >= MIN_HISTORY}


def _only(credits: list, fits: dict) -> dict[str, str]:
    """The bill each credit takes in every way of giving each credit its own bill."""
    bills = sorted({ref for refs in fits.values() for ref in refs})
    plans = [plan for plan in permutations(bills, len(credits)) if all(ref in fits[row.key] for row, ref in zip(credits, plan))]
    return {row.key: plans[0][i] for i, row in enumerate(credits) if plans and len({plan[i] for plan in plans}) == 1}


def timing(scope) -> dict[str, dict]:
    """Per free credit with a clock time: every open bill of that amount, and the one left when time decides."""
    rows = list(scope.records.values())
    bills = [row for row in rows if row.collection == 'payments' and scope.is_open_transfer(row.key) and row.get('initiated_at')]
    groups: dict[int, list] = {}
    for row in rows:
        if row.collection == 'bank_statement' and row.get('transaction_at') and scope.is_free_credit(row.key):
            groups.setdefault(row.get('amount_vnd'), []).append(row)
    paces, result = pace(scope._index), {}
    for amount, credits in groups.items():
        same = [row for row in bills if row.get('amount_vnd') == amount]
        if not same or len(same) > MAX_GROUP or len(credits) > len(same):
            continue
        notes: dict[str, list[dict]] = {}
        possible, usual = {}, {}
        for credit in credits:
            possible[credit.key], usual[credit.key], notes[credit.key] = set(), set(), []
            for bill in same:
                ref, waited, known = bill.ref.short(), _minutes(credit, bill), paces.get(bill.get('channel_code'))
                fit = 'before_bill' if before_bill(credit, bill) else 'slower_than_ever' if known and waited > known['slowest'] else 'fits'
                notes[credit.key].append(dict(payment=ref, order=f"sales_orders:{bill.get('order_id')}", minutes=waited, fit=fit))
                if fit != 'before_bill':
                    possible[credit.key].add(ref)
                if fit == 'fits':
                    usual[credit.key].add(ref)
        by_order = _only(credits, possible)
        by_pace = _only(credits, usual)
        for credit in credits:
            settled = by_order.get(credit.key) or by_pace.get(credit.key)
            basis = 'issue_order' if credit.key in by_order else 'shop_pace' if settled else None
            channel = next((row.get('channel_code') for row in same if row.ref.short() == settled), same[0].get('channel_code'))
            result[credit.ref.short()] = dict(bills=notes[credit.key], settled=settled, basis=basis, pace=paces.get(channel))
    return result
