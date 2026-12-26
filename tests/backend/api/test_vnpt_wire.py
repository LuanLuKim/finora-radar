"""Transport checks use a tiny synthetic ledger independent of the scenario generator."""
from scripts.vnpt.test_ports import ports
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import hmac
import json
import time
from urllib.parse import urlencode, urlsplit

import pytest

VN = timezone(timedelta(hours=7))
START = datetime(2026, 11, 1, tzinfo=VN)
END = START + timedelta(days=18, hours=3)
MID = 'mock-01'
BANK = '/v2/transactions'
ORDERS = '/api/v2/order/get_order_list'


def example(count=101):
    data = {name: [] for name in ('bank_statement', 'sales_orders', 'payments', 'refunds',
                                  'settlements', 'settlement_lines', 'cod_shipments')}
    for index in range(count):
        date = START + timedelta(seconds=index//2)
        version = int(date.timestamp())
        ident = f'{index:06d}'
        row = dict(merchant_id=MID, statement_line_id=ident, amount_vnd=index + 1,
                   transaction_at=date.isoformat(), booking_date=date.date().isoformat(),
                   bank_ref='REF' + ident, end_to_end_id='LOT' + ident)
        if index == 0:
            row['balance_after_vnd'] = 0
        data['bank_statement'].append((version, row))
        data['sales_orders'].append((version, dict(merchant_id=MID, order_id=ident,
                                                 channel_order_ref='S' + ident, order_time=date.isoformat())))
    return {MID: data}


def wire(sim, path=BANK, *, mid=MID, auth=None, signature=None, **query):
    con = HTTPConnection('127.0.0.1', urlsplit(sim.url).port, timeout=2)
    headers = {'Authorization': 'Bearer ' + (auth or sim.token)}
    if signature:
        headers['X-Signature'] = signature
    try:
        con.request('GET', path + '?' + urlencode(dict(shop_id=mid, **query)), headers=headers)
        response = con.getresponse()
        return response.status, json.load(response)
    finally:
        con.close()


def test_bank_window_page_since_and_scope():
    from scripts.vnpt.mock_channels import running
    data = example()
    data['other'] = {k: [] for k in data[MID]}
    with running(data) as sim:
        assert urlsplit(sim.url).port in ports(18100, 18200)
        assert wire(sim, mid='other')[0] == 401
        assert wire(sim, mid='other', auth=sim.token_for('other'))[0] == 200
        assert wire(sim, per_page=101)[0] == 400
        status, payload = wire(sim)
        assert status == 200 and len(payload['data']) == 20 and payload['data'][0]['id'] == '000100'
        assert payload['meta']['pagination']['total'] == 101
        assert 'accumulated' not in payload['data'][0]
        asc = dict(transaction_date_sort='asc', per_page=100)
        first = wire(sim, **asc)[1]['data']
        assert first[0]['accumulated'] == 0 and first[0]['amount_in'] == 1 and first[0]['amount_out'] == 0
        assert len(first) == 100
        last = wire(sim, **asc, page=2)[1]['data']
        assert len(last) == 1 and last == wire(sim, **asc, since_id=first[-1]['id'])[1]['data']
        assert not wire(sim, **asc, since_id='missing')[1]['data']
        stamp = int(START.timestamp())
        assert len(wire(sim, **asc, time_from=stamp, time_to=stamp)[1]['data']) == 2


def test_market_signature_time_and_cursor():
    from scripts.vnpt.mock_channels import running
    with running(example()) as sim:
        now = int(time.time())
        query = dict(partner_id='sim', timestamp=now, time_range_field='update_time',
                     time_from=int(START.timestamp()), time_to=int(START.timestamp()) + 86400, page_size=100)
        assert wire(sim, ORDERS, **query)[0] == 401
        def sign(stamp):
            return hmac.digest(sim.secret.encode(), f'sim{ORDERS}{stamp}{sim.token}{MID}'.encode(), 'sha256').hex()
        assert wire(sim, ORDERS, signature=sign(1), **dict(query, timestamp=1))[0] == 401
        query['signature'] = sign(now)
        assert wire(sim, ORDERS, **dict(query, time_to=int(END.timestamp())))[0] == 400
        status, body = wire(sim, ORDERS, **query)
        assert status == 200 and body['more'] and len(body['data']) == 100
        second = wire(sim, ORDERS, cursor=body['next_cursor'], **query)[1]
        assert not second['more'] and len(second['data']) == 1


@pytest.mark.parametrize('count', [0, 100, 101])
def test_fetch(count):
    from scripts.vnpt.mock_channels import running
    from backend.data_integration.channels import Bank, Marketplace
    data = example(count)
    with running(data) as sim:
        bank = Bank(sim.url, MID, sim.token, start=START)
        market = Marketplace(sim.url, MID, sim.token, sim.secret, start=START)
        for channel in bank, market:
            batch = channel.fetch({}, END)
            assert batch.complete_through == END.date() - timedelta(days=1+channel.late_days)
            assert batch.tables == {t: [row for _, row in data[MID][t]] for t in channel.sources}
            assert len(batch.versions) == count
            assert not any(channel.fetch(batch.next_cursor, END).tables.values())
        if count:
            assert batch.versions['sales_orders|000000'] == int(START.timestamp())
        assert len({r[2]['time_from'] for r in sim.requests if r[1]==ORDERS}) >= 2
        with pytest.raises(ValueError):
            bank.fetch({'since_id':'unknown'}, END)
        with pytest.raises(OSError):
            Marketplace(sim.url,MID,sim.token,'wrong',start=START).fetch({}, END)
        with pytest.raises(ValueError):
            Bank('https://example.org', MID, sim.token, start=START)


def test_no_infinite_cursor():
    from scripts.vnpt.mock_channels import running
    from backend.data_integration.channels import Marketplace
    with running(example()) as sim:
        answer = sim.answer
        def stuck(url, headers):
            status, reply = answer(url, headers)
            if 'next_cursor' in reply:
                reply.update(more=True, next_cursor='100')
            return status, reply
        sim.answer = stuck
        with pytest.raises(ValueError):
            Marketplace(sim.url,MID,sim.token,sim.secret,start=START).fetch({},END)


@pytest.mark.parametrize('fault', ['timeout', '429', '500', 'thieu_trang', 'gui_trung', 've_tre', 'dao_thu_tu',
                                   'sua_dong_cu', 'khoa_het_han', 'thieu_an'])
def test_fault(fault):
    from scripts.vnpt.mock_channels import running
    from backend.data_integration.channels import Bank
    data = example(5)
    with running(data, (fault,)) as sim:
        refresh = []
        bank = Bank(sim.url, MID, sim.token, start=START, timeout=.1,
                    refresh=lambda: refresh.append(1) or sim.token)
        until = START + timedelta(days=2)
        if fault in ('thieu_trang', 've_tre'):
            with pytest.raises(ValueError):
                bank.fetch({}, until)
        batch = bank.fetch({}, until)
        assert sim.fired == {fault}
        actual = batch.tables['bank_statement']
        assert len(refresh) == int(fault == 'khoa_het_han')
        if fault == 'thieu_an':
            assert len(actual)==4
            actual = bank.fetch(batch.next_cursor, until).tables['bank_statement']
        if fault == 'sua_dong_cu':
            assert batch.versions['bank_statement|000000'] == int(START.timestamp())+1
            assert next(r for r in actual if r['statement_line_id']=='000000')['amount_vnd'] == 2
            assert data[MID]['bank_statement'][0][1]['amount_vnd']==1
        else:
            assert sorted(actual,key=lambda r:r['statement_line_id']) == [r for _,r in data[MID]['bank_statement']]


def test_corrupt_or_slow_page():
    from scripts.vnpt.mock_channels import running
    from backend.data_integration.channels import Bank
    data = example(2)
    data[MID]['bank_statement'][1][1]['balance_after_vnd'] = 3
    with running(data, ['timeout']) as sim:
        with pytest.raises(TimeoutError):
            Bank(sim.url,MID,sim.token,start=START,budget=.1).fetch({},END)
        with pytest.raises(ValueError):
            Bank(sim.url,MID,sim.token,start=START).fetch({},END)


def test_silent_page_loss_after_page_one():
    from scripts.vnpt.mock_channels import running
    from backend.data_integration.channels import Bank
    with running(example(205), ['thieu_an']) as sim:
        bank = Bank(sim.url, MID, sim.token, start=START)
        until = START + timedelta(days=2)
        first = bank.fetch({}, until)
        assert len(first.tables['bank_statement']) == 204
        assert len(bank.fetch(first.next_cursor, until).tables['bank_statement']) == 205


def test_market_server_replays_one_page_in_place_of_another():
    from scripts.vnpt.mock_channels import running
    from backend.data_integration.channels import Marketplace
    with running(example(200)) as sim:
        answer = sim.answer
        first = []
        def replay(url, headers):
            status, reply = answer(url, headers)
            if 'next_cursor' in reply and reply['data']:
                first.append(reply['data'])
                reply['data'] = first[0]
            return status, reply
        sim.answer = replay
        with pytest.raises(ValueError):
            Marketplace(sim.url,MID,sim.token,sim.secret,start=START).fetch({},END)


def test_same_second_conflicting_records_are_retained_for_review():
    from scripts.vnpt.mock_channels import running
    from backend.data_integration.channels import Bank, Marketplace
    data = example(1)
    for table, change in [('bank_statement',dict(amount_vnd=99)), ('sales_orders',dict(channel_order_ref='other'))]:
        stamp, original = data[MID][table][0]
        data[MID][table].append((stamp,dict(original, **change)))
    with running(data) as sim:
        for channel in (Bank(sim.url,MID,sim.token,start=START),
                        Marketplace(sim.url,MID,sim.token,sim.secret,start=START)):
            batch = channel.fetch({}, END)
            rows = batch.tables[channel.sources[0]]
            assert len(rows) == 2 and rows[0] != rows[1]
            assert list(batch.versions.values()) == [stamp]
