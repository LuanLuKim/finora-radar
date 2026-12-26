"""Simulated merchant APIs. The separate batch identifier and three /sim routes are assumptions."""
import hmac
import time

from backend.common.canonical import digest
from ..profiles import BTC_PROFILE
from .http import Connector

ROUTES = {
    'sales_orders': ('/api/v2/order/get_order_list', 'order_sn'),
    'payments': ('/sim/payment', 'payment_sn'),
    'refunds': ('/api/v2/returns/get_return_list', 'return_sn'),
    'settlements': ('/api/v2/payment/get_escrow_list', 'batch_id'),
    'settlement_lines': ('/sim/escrow/detail', 'line_sn'),
    'cod_shipments': ('/sim/shipment', 'shipment_sn'),
}


class Marketplace(Connector):
    channel_id = 'market'
    sources = tuple(ROUTES)

    def __init__(self, url, merchant_id, token, secret, **kwargs):
        super().__init__(url, merchant_id, token, **kwargs)
        self.secret = secret

    def headers(self, path, params):
        message = f"{params['partner_id']}{path}{params['timestamp']}{self.token}{self.merchant_id}"
        signature = hmac.digest(self.secret.encode(), message.encode(), 'sha256').hex()
        return {**super().headers(path, params), 'X-Signature': signature}

    def read(self, http, begin, end):
        while begin <= end:
            stop = min(begin + 15*86400-1, end)
            for table, (path, alias) in ROUTES.items():
                spec = BTC_PROFILE.spec(table)
                names = {f.name for f in spec.fields if not f.pii}
                for item in self.pages(http, path, begin, stop, table == 'sales_orders'):
                    version = item['update_time']
                    if not begin <= version <= stop:
                        raise ValueError('market time outside requested window')
                    row = {k: item[k] for k in names if k in item}
                    row[spec.key_fields[0]] = item[alias]
                    yield table, version, item[alias], row
            begin = stop+1

    def pages(self, http, path, begin, end, orders):
        page, seen, total = 1, set(), None
        items = set()
        query = dict(partner_id='sim', page_size=100, time_from=begin, time_to=end)
        if orders:
            query['time_range_field'] = 'update_time'
        while True:
            if not orders:
                query['page_no'] = page
            result = http.get(path, timestamp=int(time.time()), **query)
            if total is None:
                total = result['total']
            if (type(total) is not int or total < 0 or total != result['total']
                    or len(result['data']) != min(100, total - (page-1)*100)
                    or result['more'] is not (page*100 < total)
                    or not orders and result['page_no'] != page):
                raise ValueError('incomplete market pagination')
            for row in result['data']:
                identity = digest(row)
                if identity in items:
                    raise ValueError('market page repeated records')
                items.add(identity)
                yield row
            if not result['more']:
                return
            if orders:
                cursor = result['next_cursor']
                if not cursor or cursor in seen:
                    raise ValueError('market cursor did not advance')
                seen.add(cursor)
                query['cursor'] = cursor
            page += 1
