"""Aggregate observed C02 amounts for the owner views."""
from collections import defaultdict
from datetime import date, timedelta

from .rail_evidence import bound_index, channel_matching, rail_evidence

MONEY = ('sales_vnd', 'due_vnd', 'received_vnd', 'within_vnd', 'overdue_vnd', 'refund_vnd', 'non_sales_vnd')


def fee_bps(row):
    return round(row['fee_vnd'] * 10000 / row['fee_base_vnd']) if row['fee_base_vnd'] and row['fee_vnd'] is not None else None


def channel_summary(release, ctx=None):
    baseline = release.metrics['channel_baseline']
    groups = defaultdict(dict)
    rails = defaultdict(list)
    medians = defaultdict(list)
    bands = ('0-5', '6-20', '>20')
    ageing = defaultdict(lambda: [dict(band=band, unit='business_days_after_grace', amount_vnd=0, count=0)
                                  for band in bands])
    index = bound_index(release, ctx)
    matching = channel_matching(release, index, ctx.as_of_date) if index is not None else {}
    received = defaultdict(lambda: dict(numerator=0, denominator=0))
    for row, evidence in rail_evidence(release, ctx, index):
        for part, total in received[row['channel']].items():
            received[row['channel']][part] = total + (row['metrics'].get('match_rate', {}).get(part) or 0)
        metrics, group = row['metrics'], groups[row['channel']]
        observed = ('match_rate', 'order_count', 'effective_fee_bps', 'settlement_business_days',
                    'settlement_business_days_p90', 'open_shortfall_vnd', 'open_excess_vnd',
                    'sla_on_time_rate', 'partial_receipt_orders', 'receipts_vnd', 'sales_revenue_vnd')
        rails[row['channel']].append(dict(
            partner=row.get('partner'), method=row.get('method'), **evidence,
            metrics={name: dict(metrics[name]) for name in observed if name in metrics},
            assumed_rails=row.get('ordinary_payouts', {}).get('assumed_rails'),
            over_20_vnd=row.get('shortfall_ageing_vnd', {}).get('>20')))
        for item in ageing[row['channel']]:
            item['amount_vnd'] += row.get('shortfall_ageing_vnd', {}).get(item['band'], 0)
            item['count'] += row.get('shortfall_ageing_counts', {}).get(item['band'], 0)
        fee = metrics['effective_fee_bps']
        timing = metrics.get('sla_on_time_rate', {})
        days = metrics.get('settlement_business_days', {})
        exceptions = metrics.get('exception_rate', {})
        if days.get('sample_size') and days.get('value') is not None:
            medians[row['channel']].append(days['value'])
        for key, value in dict(sales_vnd=metrics['sales_revenue_vnd']['value'],
                               received_vnd=metrics['receipts_vnd']['value'], fee_vnd=fee['numerator'],
                               fee_base_vnd=fee['denominator'], fee_samples=fee['sample_size'],
                               exception_orders=exceptions.get('numerator'), order_count=exceptions.get('denominator'),
                               on_time_count=timing.get('numerator'), on_time_samples=timing.get('denominator'),
                               settlement_samples=days.get('sample_size')).items():
            previous = group.get(key, 0)
            group[key] = previous + value if previous is not None and value is not None else None
    # Segments expose medians, not the underlying durations. Show their range,
    # never an average of medians or an unweighted average of success rates.
    for channel, group in groups.items():
        group['on_time'] = dict(numerator=group['on_time_count'], denominator=group['on_time_samples'],
                                basis='Đơn nhận đủ chậm nhất ngày hẹn / đơn phải về đến ngày chốt, kể cả chưa về hoặc thiếu.')
        group['ageing'] = ageing[channel]
        values = medians[channel] if group['settlement_samples'] else []
        group.update(settlement_min_bd=min(values, default=None), settlement_max_bd=max(values, default=None),
                     rails=rails[channel])
        if channel in matching:
            group['matching'] = dict(matching[channel], received=received[channel])
    return dict(merchant_id=release.merchant_id, start=baseline['window']['start'], end=baseline['window']['end'],
                channels=[dict(channel=key, fee_bps=fee_bps(row), **row) for key, row in sorted(groups.items())])


def dashboard_amounts(bindings, start, cut):
    first_week = start - timedelta(days=start.weekday())
    weeks = [(first_week + timedelta(days=offset)).isoformat() for offset in range(0, (cut-first_week).days+1, 7)]
    total, sales_channels = defaultdict(int), defaultdict(int)
    weekly = {week: defaultdict(int) for week in weeks}
    stores = []
    for entry, _, release in bindings:
        sums, store_week = defaultdict(int), defaultdict(int)
        baseline = release.metrics['channel_baseline']
        rails = defaultdict(int)
        for row in baseline.get('daily_rails', []):
            if start <= date.fromisoformat(row['day']) <= cut:
                rails[row['method'], row['partner']] += row['sales_vnd']
        for row in baseline['daily']:
            day = date.fromisoformat(row['day'])
            if not start <= day <= cut:
                continue
            week = (day - timedelta(days=day.weekday())).isoformat()
            for key, amount in row.items():
                if key not in {'day', 'channel'}:
                    sums[key] += amount
                    total[key] += amount
            for key in ('sales_vnd', 'received_vnd'):
                weekly[week][key] += row.get(key, 0)
            store_week[week] += row.get('sales_vnd', 0)
            if row.get('sales_vnd'):
                sales_channels[row['channel']] += row['sales_vnd']
        stores.append(dict(entry, **{key: sums[key] for key in MONEY}, fee_bps=fee_bps(sums),
                           sales_mix=[dict(method=method, partner=partner, sales_vnd=value)
                                      for (method, partner), value in sorted(rails.items()) if value],
                           weekly_sales_vnd=[store_week[week] for week in weeks]))
    return dict(stores=stores, totals={**{key: total[key] for key in MONEY}, 'fee_bps': fee_bps(total)},
                channels=[dict(channel=key, sales_vnd=amount) for key, amount in sorted(sales_channels.items())],
                weekly=[dict(week=week, sales_vnd=weekly[week]['sales_vnd'],
                             received_vnd=weekly[week]['received_vnd']) for week in weeks])


def recovery_amounts(events, start, cut):
    recovered = dict(self_arrived_vnd=0, after_intervention_vnd=0, simulated_vnd=0,
                     refunded_vnd=0, refund_cases=0, received_cases=0, attributed_vnd=0)
    seen = set()
    for event in events:
        data = event['attributes']
        effective = data.get('effective_at') or data.get('as_of')
        amount, mid = data.get('amount_vnd'), event.get('merchant_id')
        if (not effective or not start.isoformat() <= effective[:10] <= cut.isoformat()
                or not mid or not data.get('case_key') or type(amount) is not int or amount <= 0):
            continue
        case = (mid, 'case', data['case_key'])
        if data.get('simulated') is True:
            if (case, 'simulation') not in seen:
                recovered['simulated_vnd'] += amount
                seen.add((case, 'simulation'))
            continue
        ids = {(mid, 'obligation', key) for key in data.get('obligation_ids') or () if key}
        refs = tuple(sorted(set(data.get('evidence_refs') or ())))
        keys = ids | {case, (mid, 'evidence', refs)}
        if data.get('simulated') is not False or not refs or not ids or seen.intersection(keys):
            continue
        kind = data.get('obligation_kind')
        if kind == 'refund_customer':
            recovered['refunded_vnd'] += amount
            recovered['refund_cases'] += 1
        elif kind in ('collect_from_partner', 'dispute_debit', 'watch'):
            if data.get('attribution') == 'self_arrived':
                recovered['self_arrived_vnd'] += amount
            elif data.get('attribution') in ('attributed_recovery', 'after_intervention'):
                recovered['after_intervention_vnd'] += amount
                if data['attribution'] == 'attributed_recovery' and data.get('recovered_vnd') == amount:
                    recovered['attributed_vnd'] += amount
            else:
                continue
            recovered['received_cases'] += 1
        else:
            continue
        seen.update(keys)
    return recovered
