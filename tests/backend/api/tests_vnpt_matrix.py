"""Run explicitly with pytest -s under the exclusive gate. Append-only observations by seed/shop."""
import json
from time import perf_counter
import pytest
from backend.api.channel_sync import Sync
from backend.common.canonical import digest, to_plain
from scripts.vnpt import channel_world as w, mock_channels as mock
from tests_vnpt_channel_site import site, manual
from tests_vnpt_channel_compare import result, compare, verify, verify_absence, verify_source
from test_vnpt_channel_sync import register, connectors, MACHINE, WHO


@pytest.mark.parametrize('seed',w.SEEDS)
def test_matrix(tmp_path,seed):
    world=w.make_world(seed)
    views=w.channel_views(world,world.end)
    for mid in world.shops:
        start=perf_counter()
        with (site(tmp_path,world,'file',web=True) as (files,call),
              site(tmp_path,world,'channels') as (api,_),
              mock.running(views) as sim):
            register(api,mid)
            market,bank=connectors(world,sim,mid)
            svc=Sync(api,MACHINE,[market,bank])
            observed=[]
            for at in (world.start+10*w.DAY-w.timedelta(seconds=1),world.end):
                now=at+w.DAY*2
                manual(files,call,world,mid,at)
                svc.run(market,now)
                assert not api.binding(mid)[1].capabilities['payout_absence']['available']
                svc.run(bank,now)
                assert not svc.state(mid)['pending']
                reference=result(files,mid)
                compare(reference,result(api,mid))
                missing=verify(api,mid,world.truth[mid],at)
                verify_source(api,mid,views,at)
                overdue = verify_absence(api,mid,world.truth[mid],at)
                observed.append(dict(overdue=overdue,at=at.isoformat(),missing=missing,release=api.db.active_release(mid),
                    orders=len(reference['tables']['orders']),obligations=len(reference['tables']['obligations']),
                    findings=len(reference['tables']['findings']),digest=digest(reference)))
            clean=api.db.active_release(mid)
            svc.run(bank,now)
            assert clean==api.db.active_release(mid)
            sim.faults.extend(mock.FAULTS)
            attempts=[]
            for _ in range(len(mock.FAULTS)+3):
                before=svc.state(mid)['cursors']
                try:
                    outcome=svc.run(bank,now)
                    attempts.append(dict(applied=outcome['applied'],pending=outcome['pending']))
                except (ValueError,OSError) as err:
                    assert svc.state(mid)['cursors']==before
                    attempts.append(dict(error=str(err)[:120]))
                if not sim.faults:
                    break
            assert set(mock.FAULTS)==sim.fired
            svc.run(bank,now)
            q,=svc.state(mid)['pending']
            assert q['reason']=='review'
            ctx=api.binding(mid)[0]
            assert ctx.snapshot.coverage['bank_statement'].status.value=='partial'
            for name,rows in reference['tables'].items():
                if name in ctx.snapshot.collections:
                    compare(dict(tables={name:rows}),dict(tables={name:result(api,mid)['tables'][name]}))
            svc.decide(mid,q['id'],WHO,False,'Đối chiếu bản gốc',now)
            restored=api.db.active_release(mid)
            svc.run(bank,now)
            assert restored==api.db.active_release(mid) and not svc.state(mid)['pending']
            compare(reference,result(api,mid))
            assert verify(api,mid,world.truth[mid],world.end)==missing
            print('MATRIX',json.dumps(to_plain(dict(seed=seed,mid=mid,observed=observed,profile='sim-v1',
                rows={s:len(rs) for s,rs in views[mid].items()},hash=digest(views[mid]),attempts=attempts,
                faults=sorted(sim.fired),restored=restored,seconds=perf_counter()-start))),flush=True)


@pytest.mark.parametrize('seed', w.SEEDS)
def test_single_faults(seed):
    world=w.make_world(seed)
    views=w.channel_views(world,world.end)
    mid=world.shops[0]
    with mock.running(views) as sim:
        _,bank=connectors(world,sim,mid)
        baseline=bank.fetch({},world.end)
        for fault in mock.FAULTS:
            sim.fired.clear()
            sim.edited.clear()
            sim.faults.append(fault)
            try:
                seen=bank.fetch({},world.end)
            except ValueError:
                assert fault in ('thieu_trang','ve_tre')
                seen=bank.fetch({},world.end)
            if fault=='thieu_an':
                assert len(seen.tables['bank_statement'])+1==len(baseline.tables['bank_statement'])
                seen=bank.fetch(seen.next_cursor,world.end)
            if fault=='sua_dong_cu':
                before={r['statement_line_id']:r['amount_vnd'] for r in baseline.tables['bank_statement']}
                assert sum(abs(r['amount_vnd']-before[r['statement_line_id']]) for r in seen.tables['bank_statement'])==1
            else:
                assert seen==baseline
            assert sim.fired=={fault}
            print('SINGLE',seed,fault,len(seen.versions),flush=True)
