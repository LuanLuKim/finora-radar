"""Repeat on a shifted clock, changed distribution and shuffled input. Oracle uses source events only."""
from collections import Counter, defaultdict
from copy import deepcopy
import json
from random import Random
import pytest
from scripts.vnpt import channel_world as w, mock_channels
from tests_vnpt_channel_site import site, manual
from tests_vnpt_channel_compare import compare, result, verify_source, verify_absence
from test_vnpt_channel_sync import register, connectors, MACHINE
from backend.api.channel_sync import Sync
from backend.financial_intelligence.reconciliation import from_snapshot, reconcile, SOURCES
from backend.common.canonical import digest, to_plain


def ledger(world,mid,at):
    raw = {table:[row for t,row in rows if t<=at.timestamp()] for table,rows in world.events[mid].items()}
    balances = Counter()
    payouts = {}
    links = defaultdict(Counter)
    for row in raw['settlement_lines']:
        balances[row['settlement_id']] += row['amount_vnd']
    for row in raw['settlements']:
        assert balances[row['settlement_id']]==row['net_vnd']==row['gross_credit_vnd']-row['gross_debit_vnd']
        if row['bank_reference']:
            payouts[row['bank_reference']]=row['settlement_id']
    for row in raw['bank_statement']:
        if row['end_to_end_id'] in payouts:
            links[payouts[row['end_to_end_id']]][row['statement_line_id'],row['amount_vnd']]+=1
    return {sid:(v,links[sid],v-sum(n*a for (_,a),n in links[sid].items())) for sid,v in balances.items()}


def audit(api,mid,world,at,gold):
    ctx,release=api.binding(mid)
    actual=defaultdict(Counter)
    for link in release.allocations:
        if link.layer=='bank->settlement':
            actual[link.target.key][link.source.key,link.amount_vnd]+=1
    assert set(actual)<=set(gold)
    assert all(actual[k]==links for k,(_,links,_) in gold.items())
    account='SIM'+mid
    scope={(s,r.key):(account,'dec') for s in SOURCES for r in ctx.snapshot.records(s)}
    dues={r['id']:r['due'].isoformat() for r in world.truth[mid]}
    rows,cov=from_snapshot(ctx.snapshot,account,scope,dues)
    packets=reconcile(mid,account,rows,cov,at.isoformat())['packets']
    assert Counter(p['key']['business_id'] for p in packets)==Counter(gold.keys())
    errors=[]
    for p in packets:
        sid=p['key']['business_id']
        net,links,gap=gold[sid]
        expected='matched' if gap==0 else 'wait' if at.isoformat()<dues[sid] else 'investigate'
        observed=Counter((e['row_id'],e['allocated_vnd']) for e in p['evidence'] if 'allocated_vnd' in e)
        if (net,links,gap,expected)!=(p['expected_vnd'],observed,p['open_vnd'],p['disposition']):
            errors.append([sid,gap,expected,p['open_vnd'],p['disposition'],p['reason']])
    print('AUDIT', json.dumps([mid,at.isoformat(),len(gold),sum(t[0] for t in gold.values()),
                              sum(t[2] for t in gold.values()),Counter(p['disposition'] for p in packets),
                              cov,errors],default=str))
    return packets,errors


@pytest.mark.parametrize('index',[0,1,2])
def test_shifted_world(tmp_path,index):
    seed=823431
    world=w.make_world(seed,profile=(3,4,2),clock=w.START)
    mid=world.shops[index]
    for rows in world.events[mid].values():
        Random(seed).shuffle(rows)
    views=w.channel_views(world,world.end)
    all_errors=[]
    with (site(tmp_path,world,'files',web=True) as (files,call),
          site(tmp_path,world,'sync') as (api,_), mock_channels.running(views) as sim):
        register(api,mid)
        market,bank=connectors(world,sim,mid)
        svc=Sync(api,MACHINE,[market,bank])
        for at in (world.end-8*w.DAY,world.end):
            gold=ledger(world,mid,at)
            manual(files,call,world,mid,at)
            svc.run(market,at+2*w.DAY)
            assert not api.binding(mid)[1].capabilities['payout_absence']['available']
            svc.run(bank,at+2*w.DAY)
            before=api.db.active_release(mid)
            svc.run(bank,at+2*w.DAY)
            assert before==api.db.active_release(mid)
            verify_source(api,mid,views,at)
            verify_absence(api,mid,world.truth[mid],at)
            a,b=result(files,mid),result(api,mid)
            compare(a,b)
            print('EQUAL',mid,at.isoformat(),digest(a),{k:len(v) for k,v in a['tables'].items()})
            file_packets,errors=audit(files,mid,world,at,gold)
            sync_packets,other=audit(api,mid,world,at,gold)
            assert Counter(map(digest,file_packets))==Counter(map(digest,sync_packets))
            all_errors.extend(errors+other)
    assert not all_errors


@pytest.mark.parametrize('mutation',['one','missing','twice','same_amount_wrong_target','coverage'])
def test_detector(mutation):
    rows=[dict(id='a',target='01',amount=113),dict(id='b',target='02',amount=113)]
    a=dict(tables=dict(allocations=rows),coverage=dict(bank=('complete','2026-12-03')))
    b=deepcopy(a)
    data=b['tables']['allocations']
    if mutation=='one': data[0]['amount']+=1
    if mutation=='missing': data.pop()
    if mutation=='twice': data.append(data[0])
    if mutation=='same_amount_wrong_target': data[0]['target'],data[1]['target']='02','01'
    if mutation=='coverage': b['coverage']['bank']=('complete','2026-12-05')
    with pytest.raises(AssertionError):
        compare(a,b)


def test_shifted_start_gap(tmp_path):
    # A start two days after the prior profile cutoff leaves an unverified interval.
    world=w.make_world(823431,profile=(3,4,2),clock=w.START+2*w.DAY)
    at=world.end-9*w.DAY
    with site(tmp_path,world,'late') as (api,_), mock_channels.running(w.channel_views(world,world.end)) as sim:
        for mid in world.shops:
            register(api,mid)
            market,bank=connectors(world,sim,mid)
            svc=Sync(api,MACHINE,[market,bank])
            for connector in [market,bank,bank]:
                svc.run(connector,at+2*w.DAY)
            ctx,rel=api.binding(mid)
            print('START GAP',mid,rel.capabilities['payout_absence'],ctx.snapshot.coverage['bank_statement'].status)
            assert not rel.capabilities['payout_absence']['available']
            assert not any(f.code=='SETTLEMENT_LATE' for f in rel.findings)
