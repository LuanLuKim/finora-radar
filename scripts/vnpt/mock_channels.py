"""Synthetic loopback feed. Batch-to-bank reference and extra market routes are simulation assumptions."""
from scripts.vnpt.test_ports import ports
from contextlib import contextmanager
import errno
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import time
from urllib.parse import parse_qs, urlsplit


BANK = '/v2/transactions'
ORDERS = '/api/v2/order/get_order_list'
ROUTES = {
    ORDERS: ('sales_orders', 'order_id', 'order_sn'),
    '/api/v2/payment/get_escrow_list': ('settlements', 'settlement_id', 'batch_id'),
    '/api/v2/returns/get_return_list': ('refunds', 'refund_id', 'return_sn'),
    '/sim/payment': ('payments', 'payment_id', 'payment_sn'),
    '/sim/escrow/detail': ('settlement_lines', 'line_id', 'line_sn'),
    '/sim/shipment': ('cod_shipments', 'shipment_id', 'shipment_sn'),
}
FAULTS = ('timeout', '429', '500', 'thieu_trang', 'gui_trung', 've_tre', 'dao_thu_tu',
          'sua_dong_cu', 'khoa_het_han', 'thieu_an')
BANK_NAMES = dict(statement_line_id='id', transaction_at='transaction_date', description='transaction_content',
                  bank_name='bank_brand_name', bank_ref='reference_number', balance_after_vnd='accumulated')


def _transaction(version, row):
    # end_to_end_id is an independent simulated field, never copied from reference_number.
    out = {BANK_NAMES.get(k, k): v for k, v in row.items() if k != 'amount_vnd'}
    money = row['amount_vnd']
    return dict(out, update_time=version, amount_in=max(money, 0), amount_out=max(-money, 0),
                transfer_type='in' if money >= 0 else 'out')


def _market(path, q, views, lo, hi):
    if hi - lo > 15 * 86400 or path == ORDERS and q['time_range_field'] != 'update_time':
        raise ValueError
    table, key, alias = ROUTES[path]
    rows = [(v, r) for v, r in views[table] if lo <= v <= hi]
    rows.sort(key=lambda pair: (pair[0], pair[1][key]))
    size = int(q.get('page_size', '20'))
    start = int(q.get('cursor', '0')) if path == ORDERS else (int(q.get('page_no', '1')) - 1) * size
    if not 1 <= size <= 100 or start < 0:
        raise ValueError
    data = []
    for version, row in rows[start:start+size]:
        item = dict(row, update_time=version)
        item[alias] = item.pop(key)
        data.append(item)
    more = start + size < len(rows)
    result = dict(data=data, total=len(rows), more=more)
    if path == ORDERS:
        result['next_cursor'] = str(start + size) if more else ''
    else:
        result['page_no'] = start // size + 1
    return result


class _Feed:
    def __init__(self, views, faults):
        self.views = views
        self.tokens = {mid: secrets.token_hex(16) for mid in views}
        self.secret = secrets.token_hex(32)
        self.token = next(iter(self.tokens.values()))
        self.lock = threading.Lock()
        self.faults = list(faults)
        self.fired = set()
        self.edited = set()
        self.silent = set()
        self.requests = []
        if set(faults) - set(FAULTS):
            raise ValueError('unknown simulated fault')

    def token_for(self, mid):
        return self.tokens[mid]

    def bank(self, mid, query, lo, hi):
        page = int(query.get('page', '1'))
        size = int(query.get('per_page', '20'))
        if not 1 <= size <= 100 or page < 1:
            raise ValueError
        with self.lock:
            fault = self.faults.pop(0) if page == 1 and self.faults else None
            if fault:
                self.fired.add(fault)
            if fault == 'sua_dong_cu':
                self.edited.add(mid)
            if page == 1:
                self.silent.discard(mid)
                if fault == 'thieu_an':
                    self.silent.add(mid)
        if fault == 'timeout':
            time.sleep(1.5)
        if fault in ('429', '500', 'khoa_het_han'):
            return (401 if fault == 'khoa_het_han' else int(fault)), {}
        rows = sorted(self.views[mid]['bank_statement'], key=lambda pair: (pair[0], pair[1]['statement_line_id']))
        if mid in self.edited and rows:
            version, original = rows[0]
            rows[0] = (version + 1, dict(original, amount_vnd=original['amount_vnd'] + 1))
        if 'since_id' in query:
            offset = next((i+1 for i, (_, row) in enumerate(rows)
                           if row['statement_line_id'] == query['since_id']), len(rows))
            rows = rows[offset:]
        rows = [(v, r) for v, r in rows if lo <= v <= hi]
        if query.get('transaction_date_sort', 'desc') != 'asc':
            rows.reverse()
        if mid in self.silent:
            rows = rows[:-1]
        start = (page - 1) * size
        data = [_transaction(v, r) for v, r in rows[start:start+size]]
        if fault == 'thieu_trang':
            data = data[:-1]
        if fault == 'gui_trung':
            data += data[:1]
        if fault == 'dao_thu_tu':
            data.reverse()
        if fault == 've_tre':
            data = data[:-1]
        pagination = dict(total=len(rows), current_page=page, last_page=max(1, (len(rows)+size-1)//size),
                          has_more=start + size < len(rows))
        return 200, dict(data=data, meta=dict(pagination=pagination, complete=fault != 've_tre'))

    def answer(self, url, headers):
        route = urlsplit(url)
        path = route.path
        q = {k: v[0] for k, v in parse_qs(route.query).items()}
        mid = q['shop_id']
        self.requests.append((mid, path, q))
        if mid not in self.views or not hmac.compare_digest(headers.get('Authorization', ''), 'Bearer '+self.tokens[mid]):
            return 401, {}
        lo, hi = int(q.get('time_from', '0')), int(q.get('time_to', str(2**63-1)))
        if hi < lo:
            raise ValueError
        if path == BANK:
            return self.bank(mid, q, lo, hi)
        if path not in ROUTES:
            return 404, {}
        stamp = int(q['timestamp'])
        data = f"{q['partner_id']}{path}{stamp}{self.tokens[mid]}{mid}"
        expected = hmac.digest(self.secret.encode(), data.encode(), 'sha256').hex()
        if abs(time.time()-stamp) > 300 or not hmac.compare_digest(expected, headers.get('X-Signature', '')):
            return 401, {}
        return 200, _market(path, q, self.views[mid], lo, hi)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        try:
            status, payload = self.server.feed.answer(self.path, self.headers)
        except (KeyError, TypeError, ValueError):
            status, payload = 400, {}
        raw = json.dumps(payload, ensure_ascii=False).encode()
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            if status == 429:
                self.send_header('Retry-After', '0')
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass


@contextmanager
def running(views, faults=()):
    feed = _Feed(views, faults)
    for port in ports(18100, 18200):
        try:
            server = ThreadingHTTPServer(('127.0.0.1', port), _Handler)
            break
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
    else:
        raise OSError('No free test port')
    server.feed = feed
    feed.url = f'http://127.0.0.1:{port}'
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        try:
            yield feed
        finally:
            server.shutdown()
            thread.join()
