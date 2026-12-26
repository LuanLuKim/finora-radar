"""Simulated statement adapter. Overlap is by update timestamp, never by a possibly unknown since_id."""
from collections import Counter

from backend.common.canonical import digest
from .http import Connector

NAMES = dict(id='statement_line_id', transaction_date='transaction_at', transaction_content='description',
             bank_brand_name='bank_name', reference_number='bank_ref', accumulated='balance_after_vnd',
             booking_date='booking_date', value_date='value_date', end_to_end_id='end_to_end_id',
             merchant_id='merchant_id')


class Bank(Connector):
    channel_id = 'bank'
    sources = ('bank_statement',)

    def __init__(self, url, merchant_id, token, *, late_days=1, **kwargs):
        super().__init__(url, merchant_id, token, late_days=late_days, **kwargs)

    def read(self, http, begin, end):
        page, total, items = 1, None, {}
        while True:
            reply = http.get('/v2/transactions', page=page, per_page=100, transaction_date_sort='asc',
                             time_from=begin, time_to=end)
            meta = reply['meta']
            info = meta['pagination']
            if total is None:
                total = info['total']
            if (type(total) is not int or total < 0 or info['total'] != total or info['current_page'] != page
                    or info['last_page'] != max(1,(total+99)//100) or info['has_more'] is not (page*100 < total)
                    or meta['complete'] is not True):
                raise ValueError('incomplete or unstable bank pagination')
            before = len(items)
            for item in reply['data']:
                # Suppress exact notification replays only. Different contents at
                # the same ID and version must reach the review queue together.
                items[digest(item)] = item
            if len(items) - before != min(100, total-before):
                raise ValueError('missing statement rows')
            if not info['has_more']:
                break
            page += 1
        repeated = Counter(item['id'] for item in items.values())
        previous = None
        for item in sorted(items.values(), key=lambda x: (x['update_time'], x['id'])):
            row = {name: item[k] for k, name in NAMES.items() if k in item}
            incoming, outgoing = item['amount_in'], item['amount_out']
            if (any(type(v) is not int or v < 0 for v in (incoming,outgoing)) or incoming and outgoing
                    or item['transfer_type'] != ('out' if outgoing else 'in')):
                raise ValueError('invalid bank amount')
            row['amount_vnd'] = incoming - outgoing
            # Two revisions of one posting are not consecutive changes in balance.
            balance = row.get('balance_after_vnd') if repeated[item['id']] == 1 else None
            if balance is not None and (type(balance) is not int or previous is not None
                                        and previous + row['amount_vnd'] != balance):
                raise ValueError('inconsistent statement balances')
            previous = balance
            yield 'bank_statement', item['update_time'], item['id'], row
