"""Paired calendar windows for same-store, same-channel, same-method observations."""
from collections import Counter
from datetime import date, timedelta
from statistics import median

MIN_SAMPLE = 5
WINDOWS = (14, 28)


def _date(value):
    return date.fromisoformat(value[:10]) if value else None


def _fee(row):
    if row['method_code'] == 'COD':
        return row.get('carrier_fee_vnd')
    if row.get('shared_fee_line'):
        return None
    fees = [line for batch in row['settlements'] for line in batch['lines'] if line['type'] == 'payment_fee']
    if (not fees or len({line['id'] for line in fees}) != len(fees) or
            any(not line['id'] or type(line['amount_vnd']) is not int or line['amount_vnd'] > 0 for line in fees)):
        return None
    return -sum(line['amount_vnd'] for line in fees)


def _measure(value, size):
    return {'value': value, 'sample': size}


def _period(rows, start, end, cutoff):
    fees, days, late, balances = [], [], [], []
    for row in rows:
        paid, grace = _date(row['bank_date']), _date(row['due_with_grace'])
        net = row['expected_net_vnd']
        full = (row['money_state'] == 'received' and type(net) is int and net > 0 and
                row['received_vnd'] == net and paid and row['date'] <= paid <= cutoff)
        short = row['money_state'] == 'short' and type(row['balance']) is int and row['balance'] > 0
        if full:
            days.append((paid - row['date']).days)
            fee = _fee(row)
            if type(fee) is int and fee >= 0:
                fees.append(fee)
        if grace and grace < cutoff and (full or short):
            if full or row['primary_code'] in {'COD_NOT_REMITTED', 'SETTLEMENT_LATE', 'PROVIDER_HOLD'}:
                late.append(bool(short or paid > grace))
            balances.append(row['balance'] if short else 0)
    return dict(start=start.isoformat(), end=end.isoformat(), orders=len(rows),
                fee=_measure(round(sum(fees) / len(fees)) if fees else None, len(fees)),
                days=_measure(median(days) if days else None, len(days)),
                late=_measure(round(100 * sum(late) / len(late), 1) if late else None, len(late)),
                open=_measure(sum(balances) if balances else None, len(balances)))


def cohorts(release, facts):
    """Each eligible sale occurs once. Never sum batch bank totals or duplicate an order across cases."""
    result = {}
    # A settlement may serve many orders. An ambiguously repeated fee line
    # cannot be attributed in full to each of them.
    lines = Counter(line['id'] for row in facts.values() for batch in row['settlements']
                    for line in batch['lines'] if line['type'] == 'payment_fee')
    for order in release.orders:
        row = facts.get(order.order_id)
        if (not row or order.merchant_id != release.merchant_id or row['id'] != order.order_id or
                not row['ordered_at'] or row.get('cancelled_at') or not row['method_code'] or
                row['method_code'] == 'CASH' or not order.expected.eligible or order.customer_refund_gross_vnd or
                len(order.expected.capture_schedule) > 1):
            continue
        scope = (order.channel_code, row['method_code'])
        shared = any(lines[line['id']] > 1 for batch in row['settlements']
                     for line in batch['lines'] if line['type'] == 'payment_fee')
        result.setdefault(scope, {})[row['id']] = dict(row, date=_date(row['ordered_at']),
                                                      balance=order.open_exposure_vnd, shared_fee_line=shared)
    return result


def compare(rows, start, days, earliest, cutoff):
    if days not in WINDOWS or start.year < 2 or start.year >= 9999:
        raise ValueError('invalid comparison period')
    first = start - timedelta(days=days)
    last = start + timedelta(days=days - 1)
    before = _period([r for r in rows if first <= r['date'] < start], first, start - timedelta(days=1), cutoff)
    after = _period([r for r in rows if start <= r['date'] <= last], start, last, cutoff)
    complete = bool(earliest and first >= earliest and last <= cutoff)
    changes = {}
    for key in ('fee', 'days', 'late', 'open'):
        enough = complete and min(before[key]['sample'], after[key]['sample']) >= MIN_SAMPLE
        changes[key] = round(after[key]['value'] - before[key]['value'], 1) if enough else None
    return dict(before=before, after=after, changes=changes, complete=complete, min_sample=MIN_SAMPLE)
