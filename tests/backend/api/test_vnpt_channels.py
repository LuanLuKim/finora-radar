import copy
from datetime import timedelta

import pytest


def test_world_and_independent_comparator():
    from scripts.vnpt import channel_world as w
    from tests_vnpt_channel_compare import compare
    a, b = (w.make_world(s) for s in w.SEEDS[:2])
    assert a == w.make_world(w.SEEDS[0]) and a != b
    assert len(a.shops) == 2 and len(w.SEEDS)==len(set(w.SEEDS))==5
    mid = a.shops[0]
    data = w.export_files(a, a.end)[mid]
    assert len(data['bank_statement']) > 100
    assert len(w.export_files(a,a.start+timedelta(days=15))[mid]['sales_orders']) > 100
    assert {r['order_id'] for r in data['sales_orders']}.isdisjoint(
        r['order_id'] for r in w.export_files(b,b.end)[b.shops[0]]['sales_orders'])
    assert sum(r['amount_vnd'] for r in data['payments']) != sum(
        r['amount_vnd'] for r in w.export_files(b,b.end)[b.shops[0]]['payments'])
    assert any(x['due'] < a.end and x['gap'] for x in a.truth[mid])
    assert any(x['due'] > a.end for x in a.truth[mid])
    for p in a.truth[mid]:
        assert p['net'] == sum(r['amount_vnd'] for r in data['settlement_lines'] if r['settlement_id']==p['id'])
    sample = dict(tables=data, coverage={'bank_statement': str(a.end.date())})
    for fault in ('lost','twice','amount','link','period'):
        broken = copy.deepcopy(sample)
        bank = broken['tables']['bank_statement']
        if fault == 'lost':
            bank.pop()
        elif fault == 'twice':
            bank.append(bank[0])
        elif fault == 'amount':
            bank[0]['amount_vnd'] += 1
        elif fault == 'link':
            bank[0]['end_to_end_id'] = bank[-1].get('end_to_end_id')
        else:
            broken['coverage']['bank_statement'] = None
        with pytest.raises(AssertionError):
            compare(sample, broken)
    for rows in data.values():
        rows.reverse()
    compare(sample, dict(tables=w.export_files(a,a.end)[mid], coverage=sample['coverage']))


def test_manual_cutoff_and_restore(session):
    from test_vnpt_source_import import SAMPLE
    from tests_vnpt import MID
    staged = session.bank(SAMPLE,cutoff='2026-12-05',complete=True, complete_through='2026-12-03')
    assert staged[0]['summary'][0]['confirmed_until']=='2026-12-03'
    session.apply(staged)
    session.restart()
    ctx, rel = session.api.binding(MID)
    assert str(ctx.snapshot.coverage['bank_statement'].usable_window.end)=='2026-12-03'
    assert not rel.capabilities['bank_absence']['available']


from test_vnpt_source_import import session  # noqa: F401


def test_monotone_source_versions_and_deferred_rows():
    from backend.api.channel_import import classify
    previous = dict(order_id='Z', merchant_id='SHOP', fulfillment_status='in_transit', gmv_vnd=75000)
    latest = dict(previous, fulfillment_status='delivered', delivered_at='2026-12-03T15:00:00+07:00')
    assert classify('sales_orders',previous,latest,5,6)=='advance'
    assert classify('sales_orders',previous,previous,5,8)=='duplicate'
    assert classify('sales_orders',previous,latest,5,4)=='old'
    for version,row in [(5,latest),(None,latest),(6,dict(latest,gmv_vnd=74999)),
                        (6,dict(latest,order_id='ZZ')),(6,dict(latest,delivered_at=None))]:
        assert classify('sales_orders',previous,row,5,version)=='review'
    assert classify('sales_orders',latest,previous,6,8)=='review'
    assert classify('refunds',dict(status='pending'),dict(status='completed',completed_at='t'),None,2)=='review'


def test_batch_balance_and_chunk_limits():
    from backend.api.channel_import import csv_files, invalid_lots
    from backend.data_integration.merchant_files import read_table
    rows = [dict(statement_line_id=str(i),merchant_id='SHOP',booking_date='2026-12-03',amount_vnd=i)
            for i in range(10001)]
    assert [len(read_table(f)[1]) for f in csv_files({'bank_statement':rows})]==[10000,1]
    assert invalid_lots([dict(settlement_id='s',net_vnd=9,gross_credit_vnd=10,gross_debit_vnd=1)],
                        [dict(settlement_id='s',amount_vnd=9)])=={'s'}


def test_preparation_and_quarantine(session):
    from types import SimpleNamespace
    from backend.api.channel_import import prepare
    from tests_vnpt import MID
    from datetime import datetime
    stamp = datetime.fromisoformat('2026-12-05T23:59:59+07:00')
    version = int(stamp.timestamp())
    def batch(records, versions):
        return SimpleNamespace(tables=records, versions=versions, next_cursor={},complete_through=stamp.date())
    rows = [dict(merchant_id=MID,statement_line_id=f't-{i}', amount_vnd='bad', booking_date='2026-12-04')
            for i in range(61)]
    rows.append(dict(rows[0],statement_line_id='ok',amount_vnd=13000))
    data = batch(dict(bank_statement=rows), {'bank_statement|'+r['statement_line_id']:version for r in rows})
    plan = prepare(session.snapshot, {}, 'a', data, stamp, {'a':['bank_statement'],'b':['bank_statement']})
    assert len(plan.state['pending'])==61
    assert len(plan.files)==1 and not plan.coverage['bank_statement'].attested_complete
    assert plan.coverage['bank_statement'].rows_quarantined==61
    assert plan.coverage['bank_statement'].status.value.lower()=='partial'
    order = dict(order_id='gone',merchant_id=MID,payment_id='P5',provider_code='P01',status='success',
                 method_code='CARD',channel_code='POS',amount_vnd=11000,initiated_at=stamp.isoformat())
    data = batch(dict(payments=[order]),{'payments|P5':version})
    plan = prepare(session.snapshot,{},'m',data,stamp,{'m':['payments']})
    assert plan.state['pending'][0]['reason']=='parent'
    data = batch(dict(payments=[order]),{'payments|P5':version+1})
    plan = prepare(session.snapshot,{},'m',data,stamp,{'m':['payments']})
    assert plan.state['pending'][0]['reason']=='future'


def test_live_views(tmp_path):
    from scripts.vnpt import channel_world as w, mock_channels
    from tests_vnpt_channel_site import site, manual
    from tests_vnpt_channel_compare import verify
    from backend.data_integration.channels import Bank, Marketplace
    world = w.make_world(w.SEEDS[0])
    mid = world.shops[0]
    views = w.channel_views(world,world.end)
    with mock_channels.running(views) as srv:
        for connector in [Bank(srv.url,mid,srv.token,start=world.start),
                          Marketplace(srv.url,mid,srv.token,srv.secret,start=world.start)]:
            batch = connector.fetch({},world.end+w.DAY*2)
            for name,rows in batch.tables.items():
                assert sorted(rows,key=str_id(name))==sorted((r for v,r in views[mid][name]),key=str_id(name))
    with site(tmp_path,world,'file',web=True) as (api,call):
        manual(api,call,world,mid,world.end)
        assert verify(api,mid,world.truth[mid],world.end)


def str_id(name):
    from scripts.vnpt.channel_world import KEYS
    return lambda row: row[KEYS[name]]
