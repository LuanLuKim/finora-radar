"""C only. Read the committed v1 object over HTTP. Pass it intact to the trusted B entry."""
import json
from base64 import b64encode
from dataclasses import replace
from datetime import datetime, timedelta
import pytest
from tests_vnpt_site import MID, WHO, site
from test_vnpt_discrepancy_api import DX, APPROVE, REVIEWER, post_dx, doc
from test_vnpt_discrepancy_bank import bank
from test_vnpt_channel_sync import register, MACHINE
from backend.common.canonical import digest
from backend.financial_intelligence.reconciliation import SOURCES
from backend.financial_intelligence.reconciliation_store import publish
from backend.orchestrator import discrepancies as dx, published_discrepancies as pub

PATH = f'/api/merchants/{MID}/reconciliations'
VARIANTS = [(600000,240000,358000,2000), (781013,100901,680039,73)]


class Bridge:
    def __init__(self, call, values=VARIANTS[0], key='K', start='2026-12-20T09:00:00+07:00'):
        self.call = call
        ctx, release = call.api.binding(MID)
        self.store = call.api.workflow.store
        self.state = dict(ctx=ctx,release=release)
        self.account = 'settlement-' + key
        self.ref = 'period-' + key
        self.due = datetime.fromisoformat(start) + timedelta(days=2)
        self.total, a, b, self.gap = values
        self.rows = [self.row(0,key,reference=self.ref,net_vnd=self.total,due_at=self.clock(0)),
                     self.row(1,key+'-L',settlement_id=key,amount_vnd=self.total,line_type='sale'),
                     self.row(2,key+'-2',reference=self.ref,amount_vnd=b),
                     self.row(2,key+'-1',reference=self.ref,amount_vnd=a)]

    def clock(self, hour):
        return (self.due+timedelta(hours=hour)).isoformat()

    def row(self, index, rid, **fields):
        return dict(shop_id=MID,source_account=self.account,origin_period=self.due.strftime('%Y-%m'),
                    currency='VND',source_id=SOURCES[index],row_id=rid,revision=1,at=self.clock(-48),**fields)

    def packet(self, rows, hour=0, missing=False):
        at = self.clock(hour)
        coverage = [dict(source_id=s,complete=True,through=at) for s in SOURCES if not missing or s!=SOURCES[2]]
        p, = publish(self.call.api.db,MID,self.account,rows,coverage,at,
                     release_id=self.state['release'].release_id)
        url = PATH+'/'+digest(p['key'])+'/'+str(p['revision'])
        code, saved = self.call('GET',url)
        assert code==200 and saved==p
        print('SAVED',json.dumps(dict(path=url,response=saved)))
        return saved

    def send(self, p, **options):
        before = digest(p)
        receipt = pub.receive(self.store,self.state,p,required_sources=SOURCES,period_ref=self.ref,**options)
        assert before==digest(p)
        print('RECEIPT',receipt['revision'],receipt['route'],receipt['case_id'],receipt['existing'])
        return receipt

    def get(self, path):
        code, data = self.call('GET',DX+path)
        assert code==200
        return data

    def fee(self):
        return dict(row_id='adjust-7',source_id='contract-provider',revision=1,period_ref=self.ref,
                    amount_vnd=self.gap,contract_id='extra-12',effective_from=self.clock(-48),
                    effective_until=self.clock(48),incurred_at=self.clock(-1))


@pytest.fixture(params=VARIANTS)
def flow(request,site):
    offset = VARIANTS.index(request.param)
    return Bridge(site,request.param,['K','A-007'][offset],
                  ['2026-12-20T09:00:00+07:00','2026-11-26T23:59:41+07:00'][offset])


def test_fee_reopen(flow,site):
    f=flow
    early=f.packet(f.rows,-1)
    assert f.send(early)['route']=='wait'
    assert not pub.recheck(f.store,f.state,f.clock(-1))
    assert pub.recheck(f.store,f.state,f.clock(0))[0]['route']=='missing_source'
    p=f.packet([],0)
    assert (p['received_vnd'],p['allocated_vnd'],p['open_vnd'])==(f.total-f.gap,f.total-f.gap,f.gap)
    receipt=f.send(p,origin='ERP')
    assert f.send(p)['existing'] and receipt['route']=='investigate'
    path='/'+receipt['case_id']
    assert f.get(path)['result']['unexplained_vnd']==f.gap
    f.send(f.packet([],1),additional_fee=f.fee())
    file=f.get(path)
    assert file['result']['paid_later_vnd']==file['result']['unexplained_vnd']==0
    assert file['result']['explained_vnd']==f.gap and not file['case']['order_ids']
    v=file['version_no']
    assign=dict(recipient='ACC-KHOA',reviewer=REVIEWER,due_at=f.clock(48),note='Đổi ca',version_no=v)
    post_dx(site,assign,path+'/assign')
    post_dx(site,dict(APPROVE,version_no=v),path+'/decision',403,'ACC-KHOA')
    post_dx(site,dict(assign,recipient=WHO),path+'/assign')
    assert site('GET',DX+path,who='ACC-KHOA')[0]==403
    decision=dict(APPROVE,version_no=v)
    post_dx(site,decision,path+'/decision',who=REVIEWER)
    assert f.get(path)['status']=='APPROVED'
    assert f.send(f.packet([],2))['case_id']==receipt['case_id']
    assert f.send(p)['existing']
    file=f.get(path)
    assert file['status']=='REOPENED' and file['result']['unexplained_vnd']==f.gap
    assert file['decisions'][0]['actor']==REVIEWER and len(file['assignments'])==2
    post_dx(site,decision,path+'/decision',409,REVIEWER)
    note=dict(doc(kind='CUSTOMER'),data=b64encode('Xin xác minh lại'.encode()).decode())
    assert post_dx(site,note,path+'/documents')['result']['disputed']
    assert f.get('')['case_count']==1


def test_credits(flow,site):
    f=flow
    p=f.packet(f.rows,0,missing=True)
    assert f.send(p)['route']=='missing_source' and not f.get('')['cases']
    due=f.packet([],2)
    path='/'+f.send(due)['case_id']
    line=f'26/12/2026 08:00:00,paid,{f.gap},,{f.ref}'
    post_dx(site,bank(line+'x',key='other'),path+'/documents')
    assert f.get(path)['result']['unexplained_vnd']==f.gap
    for i in range(2):
        post_dx(site,bank(line),path+'/documents')
        data=f.get(path)['result']
        assert data['paid_later_vnd']==f.gap and data['unexplained_vnd']==0
    credit=f.row(2,'paid',reference=f.ref,amount_vnd=f.gap,kind='compensation')
    credit['at']='2026-12-26T08:00:00+07:00'
    matched=f.packet([credit],744)
    assert matched['disposition']=='matched' and f.send(matched)['route']=='matched'
    result=f.get(path)['result']
    assert result['paid_later_vnd']==result['unexplained_vnd']==0
    update=dict(credit,amount_vnd=f.gap+1,revision=2)
    assert f.send(f.packet([update],745))['route']=='review_change'
    assert f.get(path)['result']['unexplained_vnd']==0


def test_absent_statement_pending(site):
    f=Bridge(site)
    absent=f.packet(f.rows[:2],missing=True)
    assert absent['received_vnd'] is None and absent['open_vnd'] is None
    assert f.send(absent)['route']=='missing_source'
    item,=f.get('')['pending']
    assert item['open_vnd'] is None
    assert f.send(f.packet(f.rows[2:],1))['route']=='investigate'


def test_pending_read_permission(site):
    f=Bridge(site)
    register(site.api,MID)
    actor=site.api.principal(MACHINE)
    f.send(f.packet(f.rows,-1))
    assert site('GET',DX,who=MACHINE)[0] in [401,403]
    assert site('GET',PATH,who=MACHINE)[0] in [401,403]
    with pytest.raises(PermissionError):
        print('INTERNAL',dx.overview(f.store,f.state,actor)['pending'])


def test_rollback_and_access(site,monkeypatch):
    f=Bridge(site)
    register(site.api,MID)
    actor=site.api.principal(MACHINE)
    p=f.packet(f.rows)
    original=f.store.put
    def interrupted(zone,kind,*args,**kwargs):
        if kind==pub.KIND:
            raise OSError('interrupt before receipt')
        return original(zone,kind,*args,**kwargs)
    with monkeypatch.context() as ctx:
        ctx.setattr(f.store,'put',interrupted)
        with pytest.raises(OSError):
            f.send(p)
    assert not f.get('')['cases']
    cid=f.send(p)['case_id']
    assert f.send(p,origin='ERP')['existing'] and f.get('')['case_count']==1
    for principal in (actor,replace(site.api.principal(WHO),roles={'elsewhere':'owner'})):
        for func in (dx.case_file,dx.dossier):
            with pytest.raises(PermissionError):
                func(f.store,f.state,cid,principal)
        for func in (dx.assign,dx.add_fee_evidence,dx.decide,dx.add_document):
            with pytest.raises(PermissionError):
                func(f.store,f.state,principal,cid,{})
    for suffix in ('/assign','/fee-evidence','/decision'):
        assert site('POST',DX+'/'+cid+suffix,{},who=MACHINE)[0] in (401,403)
    assert site('GET',PATH.replace(MID,'elsewhere'))[0] in (403,404)


def test_matched_and_conflicting_line(site):
    f=Bridge(site)
    extra=f.row(2,'balance',reference=f.ref,kind='compensation',amount_vnd=f.gap)
    assert f.send(f.packet([extra,*f.rows]))['case_id'] is None
    assert not f.get('')['cases']
    g=Bridge(site,key='different')
    g.rows[1]['amount_vnd']-=1
    p=g.packet(g.rows,missing=True)
    assert p['disposition']=='investigate'
    receipt=g.send(p)
    assert receipt['case_id'] and receipt['missing']==['bank_statement']


def test_pending_other_shop(site):
    f=Bridge(site)
    f.send(f.packet(f.rows,-1))
    outsider=replace(site.api.principal(WHO),roles={'elsewhere':'owner'})
    with pytest.raises(PermissionError):
        print('OTHER SHOP',dx.overview(f.store,f.state,outsider)['pending'])


def test_unallocated_and_recovery(site):
    f=Bridge(site)
    extra=f.row(2,'unsure',amount_vnd=19,related_id='K',reference='not-exact')
    absent=f.packet(f.rows[:2],missing=True)
    try:
        f.send(absent)
    except ValueError as exc:
        print('REJECTED',str(exc))
    assert not f.get('')['cases']
    p=f.packet([extra,*f.rows[2:]],1)
    receipt=f.send(p)
    assert receipt['unallocated_vnd']==19 and p['received_vnd']==598019
    assert f.get('/'+receipt['case_id'])['result']['unexplained_vnd']==2000
