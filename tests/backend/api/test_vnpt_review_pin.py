import pytest

from backend.api.channel_sync import Sync
from backend.shared_state.errors import VersionConflict
from test_vnpt_channel_sync import register, connectors, MACHINE, WHO, site, mock_channels, w


def test_review_pin(tmp_path):
    world=w.make_world(65,profile=(2,1))
    mid=world.shops[0]
    now=world.end+w.DAY*2
    with site(tmp_path,world,'pin',web=True) as (api,call), mock_channels.running(w.channel_views(world,world.end)) as sim:
        register(api,mid)
        market,bank=connectors(world,sim,mid)
        svc=Sync(api,MACHINE,[market,bank])
        svc.run(market,now)
        svc.run(bank,now)
        sim.faults.append('sua_dong_cu')
        svc.run(bank,now)
        q,=svc.state(mid)['pending']
        row=dict(q['row'],amount_vnd=q['row']['amount_vnd']+8)
        body=dict(files=[dict(w.csv_file('bank_statement',[row]),correction=True)],
                  cutoff=str(world.end.date()),release_id=api.binding(mid)[1].release_id)
        path=f'/api/merchants/{mid}/source-import/'
        code,preview=call(path+'preview',body)
        assert code==200 and not preview['errors'],preview.get('errors')
        code,result=call(path+'apply',dict(body,confirm=True,preview_id=preview['preview_id']))
        assert code==200 and result['applied']
        with pytest.raises(VersionConflict):
            svc.decide(mid,q['id'],WHO,True,'Đã so bản trước',now)
        svc.run(bank,now)
        updated,=svc.state(mid)['pending']
        assert updated['id']!=q['id']
        saved=next(r for r in api.binding(mid)[0].snapshot.records('bank_statement') if r.key==q['key'])
        assert saved.get('amount_vnd')==row['amount_vnd']
