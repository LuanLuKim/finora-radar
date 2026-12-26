from base64 import b64encode
from collections import Counter
from dataclasses import replace
from itertools import count

import pytest
from tests_vnpt import MID, evaluate, flow, world
from tests_vnpt_site import BASE, site  # noqa: F401

from backend.common.canonical import digest
from backend.governance.identity import Principal
from backend.orchestrator import discrepancies as dx
from backend.shared_state.zones import InMemoryZoneStore

ROUTE = BASE + '/discrepancies'
COUNT = count()


@pytest.fixture(scope='module')
def demo(tmp_path_factory):
    return evaluate(tmp_path_factory.mktemp('evidence'), world())


def row(report, bucket):
    return next(r for r in report['breakdown'] if r['bucket'] == bucket and r['amount_vnd'])


def test_money_only_from_selected_release_rows(demo):
    from backend.orchestrator.discrepancy_evidence import from_release
    causes = dict(fee='FEE', refund='REFUND', pending='NOT_DUE', outstanding='PARTNER_OWES')
    report = flow(demo)
    orders = [row(report, key)['order_id'] for key in (*causes, 'unverified')]
    expected = Counter()
    ids = set()
    for line in flow(demo, orders)['breakdown']:
        if line['bucket'] in causes and line['amount_vnd']:
            cause = causes[line['bucket']]
            expected[cause] += line['amount_vnd']
            ids.add(digest([cause, line['order_id'], line['reason'], line['evidence_ids']]))
    actual = Counter()
    events = from_release(demo.context, demo.release, orders, 'gross')
    for e in events:
        assert e.source == 'ENGINE' and e.evidence_ids and e.order_id in orders
        actual[e.cause] += e.amount_vnd
    assert actual == expected and {e.event_id for e in events} == ids
    net = from_release(demo.context, demo.release, orders, 'net')
    assert [e for e in events if e.cause != 'FEE'] == net


def intake(orders, gap, key='ext', **changes):
    return dict(dict(source_system='ERP', external_case_id=key, external_version=1, channel='QR',
                     currency='VND', basis='gross', expected_amount=10000000 + gap, received_amount=10000000,
                     as_of='2026-12-02T23:59:59+07:00', order_ids=orders), **changes)


def post(site, body, suffix=''):
    head = site('GET', ROUTE)[1]
    code, out = site('POST', ROUTE + suffix, dict(body, release_id=head['release_id'],
                     expected_version=head['version'], request_id=f'evidence-{next(COUNT):08d}'))
    assert code == 200, out
    return out


def test_net_gross_and_document_corroboration(site):
    flow = site('GET', BASE + '/overview')[1]['cashflow']
    fee = row(flow, 'fee')
    order, amount = fee['order_id'], fee['amount_vnd']
    gross = intake([order], amount + 123)
    first = post(site, gross)
    assert first['result']['unexplained_vnd'] == 123
    repeated = post(site, gross)
    assert repeated['version'] == first['version'] and repeated['version_no'] == first['version_no']
    net = post(site, intake([order], 123, key='net', basis='net'))
    assert net['result']['unexplained_vnd'] == first['result']['unexplained_vnd']
    assert not net['result']['active']
    path = '/' + first['case_id']
    stamp = gross['as_of']
    header = 'Mã đơn,Mã dòng,Loại khoản,Số tiền,Trạng thái,Thời điểm\n'
    for total in [amount, amount + 1]:
        csv = header + f'{order},F1,commission,-10,completed,{stamp}\n{order},F2,payment_fee,-{total-10},completed,{stamp}\n'
        doc = dict(doc_type='PARTNER_STATEMENT', doc_key='fees', file_name='fees.csv',
                   issued_at=stamp, data=b64encode(csv.encode()).decode())
        got = post(site, doc, path + '/documents')
        if total == amount:
            assert got['result']['explained_vnd'] == amount and len(got['result']['active']) == 3
            assert set(got['result']['by_cause'][0]['evidence_ids']) == set(fee['evidence_ids'])
        else:
            assert got['status'] == 'CONFLICT' and got['result']['explained_vnd'] == 0


def test_unknown_order_and_unverified_lead(site):
    report = site('GET', BASE + '/overview')[1]['cashflow']
    line = row(report, 'unverified')
    got = post(site, intake([line['order_id'], 'NO_SUCH_ORDER'], 1000000))
    assert got['missing_order_ids'] == ['NO_SUCH_ORDER']
    assert any(set(l['evidence_ids']) == set(line['evidence_ids']) for l in got['open_leads'])
    assert all(r['cause'] != 'PARTNER_OWES' for r in got['result']['by_cause'])


def test_new_release_retracts_only_its_own_evidence(demo):
    store = InMemoryZoneStore()
    author = Principal('a', 'Nhập', {MID: 'owner'})
    approver = Principal('b', 'Duyệt', {MID: 'accountant'})
    state = dict(ctx=demo.context, release=demo.release)
    line = row(flow(demo), 'fee')
    order = line['order_id']
    case = intake([order], line['amount_vnd'])

    def guarded(data):
        head = dx.overview(store, state)
        return dict(data, release_id=head['release_id'], expected_version=head['version'],
                    request_id=f'engine-{next(COUNT):08d}')

    first = dx.receive(store, state, author, guarded(case))
    cid = first['case_id']
    assert first['result']['status'] == 'EXPLAINED'
    dx.decide(store, state, approver, cid, guarded(dict(version_no=first['version_no'], decision='approve', note='Đủ')))
    state['release'] = replace(demo.release, release_id='second', orders=[o for o in demo.release.orders if o.order_id != order])
    out = dx.receive(store, state, author, guarded(case))
    assert out['status'] == 'REOPENED' and out['result']['unexplained_vnd'] == line['amount_vnd']
    history = dx.case_file(store, state, cid)
    assert history['events'][-1]['kind'] == 'withdraw' and history['events'][-1]['source'] == 'ENGINE'
    assert history['events'][-1]['refers'] == history['events'][0]['event_id']
    assert history['missing_order_ids'] == [order] and len(history['decisions']) == 1
    state['release'] = replace(demo.release, release_id='third')
    restored = dx.receive(store, state, author, guarded(case))
    assert restored['result']['status'] == 'EXPLAINED' and restored['result']['explained_vnd'] == line['amount_vnd']
