import sqlite3
import pytest
from scripts.vnpt import channel_world as w, mock_channels
from tests_vnpt_channel_site import site, manual
from tests_vnpt_channel_compare import result, compare, verify
from backend.data_integration.channels import Bank, Marketplace
from backend.governance.authz import require
from tests_vnpt_site import WHO

MACHINE = 'import-simulator'


def register(api,mid):
    api.db.put_account(MACHINE,dict(name='Import',email='test@example.invalid',
                                   merchants=[dict(merchant_id=mid,access='importer')]))


def connectors(world,sim,mid):
    args = sim.url, mid, sim.token_for(mid)
    return [Marketplace(*args,sim.secret,start=world.start,overlap_days=30),
            Bank(*args,start=world.start,overlap_days=30)]


def test_migration_and_denied_routes(tmp_path):
    world=w.make_world(123)
    mid,other=world.shops
    with sqlite3.connect(tmp_path/'old.sqlite') as db:
        db.execute("""CREATE TABLE account_merchants (account_id TEXT NOT NULL,merchant_id TEXT NOT NULL,
                   access TEXT NOT NULL CHECK(access IN ('owner','manager','accountant')),
                   position INTEGER NOT NULL, PRIMARY KEY(account_id, merchant_id))""")
        db.execute("insert into account_merchants values ('staff',?,'accountant',0)",(mid,))
    with site(tmp_path,world,'old',web=True) as (api,call):
        register(api,mid)
        actor=api.principal(MACHINE)
        assert require(actor,mid,'import')=='importer'
        for access in ('read','investigate','approve_1','approve_2','handoff','dispose','propose'):
            with pytest.raises(PermissionError):
                require(actor,mid,access)
        with pytest.raises(PermissionError):
            require(actor,other,'import')
        with pytest.raises(PermissionError):
            require(api.principal(WHO),mid,'import')
        for path in ('/api/session','/api/merchants','/api/account',f'/api/merchants/{mid}/profile',
                     f'/api/merchants/{mid}/assurance/discrepancies',f'/api/merchants/{mid}/source-import/catalog'):
            assert call(path,None,MACHINE)[0] in (401,403)
        for path in ('assurance/discrepancies/x/decision','source-import/apply'):
            assert call(f'/api/merchants/{mid}/'+path,{'channel':True},MACHINE)[0] in (401,403)
        assert call('/api/merchants',None,'importer')[0] in (401,403)


@pytest.mark.parametrize('stage',['fetched','published','before_cursor','committed'])
def test_durable_restart(tmp_path,stage):
    from backend.api.channel_sync import Sync
    world=w.make_world(26,profile=(2,1))
    mid=world.shops[0]
    now=world.end+w.DAY*2
    def crash(point):
        if point==stage:
            raise RuntimeError('power cut')
    with mock_channels.running(w.channel_views(world,now)) as sim:
        market,bank=connectors(world,sim,mid)
        with site(tmp_path,world,'channel') as (api,_):
            register(api,mid)
            service=Sync(api,MACHINE,[market,bank])
            before=api.db.active_release(mid)
            with pytest.raises(RuntimeError,match='power cut'):
                service.run(market,now,checkpoint=crash)
            if stage!='committed':
                assert api.db.active_release(mid)==before
                assert not service.state(mid).get('cursors')
        with site(tmp_path,world,'channel') as (api,_):
            service=Sync(api,MACHINE,[market,bank])
            service.run(market,now)
            assert not api.binding(mid)[1].capabilities['payout_absence']['available']
            service.run(bank,now)
            assert api.binding(mid)[1].capabilities['payout_absence']['available']
            head=api.db.active_release(mid)
            service.run(bank,now)
            assert api.db.active_release(mid)==head
            assert not service.state(mid)['pending']
            assert verify(api,mid,world.truth[mid],world.end)
            channel = result(api,mid)
        with site(tmp_path,world,'manual',web=True) as (api,call):
            manual(api,call,world,mid,world.end)
            compare(result(api,mid),channel)


def test_checked_watermark_and_race(tmp_path,monkeypatch):
    from backend.api.channel_sync import Sync
    from backend.shared_state.errors import VersionConflict
    from dataclasses import replace
    world=w.make_world(23,profile=(2,2))
    mid=world.shops[0]
    now=world.start+w.DAY*4
    with site(tmp_path,world,'race') as (api,_), mock_channels.running(w.channel_views(world,now)) as sim:
        register(api,mid)
        market,bank=connectors(world,sim,mid)
        svc=Sync(api,MACHINE,[market,bank])
        assert svc.start() is None
        real=bank.fetch
        def offline(*args,**kwargs):
            assert not api._lock._is_owned()
            raise TimeoutError()
        monkeypatch.setattr(bank,'fetch',offline)
        with pytest.raises(TimeoutError):
            svc.run(bank,now)
        svc.run(market,now)
        assert api.binding(mid)[0].as_of_date==world.start.date()+w.DAY*2
        assert not api.binding(mid)[1].capabilities['bank_absence']['available']
        calls=[]
        publish=api.db.publish
        def race(*args,**kwargs):
            calls.append(1)
            if len(calls)==1:
                raise VersionConflict('409')
            return publish(*args,**kwargs)
        monkeypatch.setattr(api.db,'publish',race)
        monkeypatch.setattr(bank,'fetch',lambda *a,**k: replace(real(*a,**k),complete_through=world.start.date()))
        svc.run(bank,now)
        assert len(calls)==2
        assert api.binding(mid)[0].snapshot.coverage['bank_statement'].usable_window.end==world.start.date()
        monkeypatch.setattr(bank,'fetch',real)
        svc.run(bank,now)
        assert api.binding(mid)[1].capabilities['bank_absence']['available']
        svc.run(market,now+w.DAY)
        assert not api.binding(mid)[1].capabilities['bank_absence']['available']
        svc.run(bank,now+w.DAY)
        assert api.binding(mid)[1].capabilities['bank_absence']['available']


def test_late_start_does_not_attest_gap(tmp_path):
    from backend.api.channel_sync import Sync
    world=w.make_world(18,profile=(2,1))
    mid=world.shops[0]
    with site(tmp_path,world,'gap') as (api,_), mock_channels.running(w.channel_views(world,world.end)) as sim:
        register(api,mid)
        bank=Bank(sim.url,mid,sim.token,start=world.start+w.DAY*2)
        svc=Sync(api,MACHINE,[bank])
        svc.run(bank,world.end+w.DAY*2)
        assert not api.binding(mid)[1].capabilities['bank_absence']['available']


def test_source_state_review_and_omitted_fields(tmp_path):
    from backend.api.channel_sync import Sync
    world=w.make_world(37,profile=(2,1))
    mid=world.shops[0]
    now=world.end+w.DAY*2
    views=w.channel_views(world,world.end)
    rows=views[mid]['sales_orders']
    for i in (0,2):
        rows[i][1]['fulfillment_status']='in_transit'
    with site(tmp_path,world,'status') as (api,_), mock_channels.running(views) as sim:
        register(api,mid)
        market,bank=connectors(world,sim,mid)
        svc=Sync(api,MACHINE,[market,bank])
        svc.run(market,now)
        ref=rows[0][1]['channel_order_ref']
        for i in (0,2):
            stamp,row=rows[i]
            new=dict(row,fulfillment_status='delivered',delivered_at=row['order_time'])
            if i==0:
                del new['channel_order_ref']
            rows[i]=(stamp+1,new)
        svc.run(market,now)
        order=next(r for r in api.binding(mid)[0].snapshot.records('sales_orders') if r.key==rows[0][1]['order_id'])
        assert order.get('channel_order_ref')==ref and order.get('fulfillment_status')=='delivered'
        svc.run(bank,now)
        sim.faults.append('sua_dong_cu')
        svc.run(bank,now)
        q,=svc.state(mid)['pending']
        with pytest.raises(PermissionError):
            svc.decide(mid,q['id'],MACHINE,True,'Note',now)
        svc.decide(mid,q['id'],WHO,True,'Đã so chứng từ gốc',now)
        assert not svc.state(mid)['pending']
        row=next(r for r in api.binding(mid)[0].snapshot.records('bank_statement') if r.key==q['key'])
        assert row.get('amount_vnd')==q['row']['amount_vnd'] and row.revision==2


def test_cold_bank_outage_and_silent_recovery(tmp_path):
    from backend.api.channel_sync import Sync
    world=w.make_world(101,profile=(2,1))
    mid=world.shops[0]
    now=world.end+w.DAY*2
    with site(tmp_path,world,'cold') as (api,_), mock_channels.running(
            w.channel_views(world,now),['thieu_trang','thieu_an']) as sim:
        register(api,mid)
        market,bank=connectors(world,sim,mid)
        svc=Sync(api,MACHINE,[market,bank])
        svc.run(market,now)
        with pytest.raises(ValueError):
            svc.run(bank,now)
        assert not any(f.code=='SETTLEMENT_LATE' for f in api.binding(mid)[1].findings)
        assert 'bank' not in svc.state(mid)['cursors']
        svc.run(bank,now)
        svc.run(bank,now)
        verify(api,mid,world.truth[mid],world.end)
        actual={f.scope_id:f.exposure_vnd for f in api.binding(mid)[1].findings if f.code=='SETTLEMENT_LATE'}
        expected={p['order']:p['net'] for p in world.truth[mid] if not p['movements'] and p['net']
                  and p['due'].date()<world.end.date()}
        assert expected and actual==expected
