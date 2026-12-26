"""A fresh shop, real sockets, source files and simulated partner endpoints. No Z3/Z8 fixtures."""
from collections import Counter
from datetime import timedelta
from itertools import count
import json
import time

import pytest
from scripts.vnpt import channel_world as w, mock_channels
from tests_vnpt_channel_site import site, manual
from tests_vnpt_site import WHO
from test_vnpt_channel_sync import register, MACHINE
from test_vnpt_discrepancy_bank import bank

REVIEW = 'ACC-MAI'
SEQ = count()


def setup(world, mid):
    # The contract and the source partition come from the issuer. No outcomes in the configuration.
    tables = world.events[mid]
    batches = {r['settlement_id']: dict(period='p-11', due_at=world.end.isoformat(),
                                       period_ref=r['bank_reference'] or None)
               for _, r in tables['settlements']}
    return dict(account='collection', batches=batches,
                bank_periods={r['statement_line_id']:'p-11' for _, r in tables['bank_statement']},
                checkpoints=[world.end.isoformat()])


def wait_for(check, timeout=20):
    end = time.monotonic()+timeout
    while time.monotonic()<end:
        if value := check():
            return value
        time.sleep(.05)
    raise AssertionError('scheduled work did not arrive')


def paths(mid):
    base = '/api/merchants/'+mid
    return base+'/reconciliations', base+'/assurance/discrepancies'


def post(call, path, data, actor=WHO, status=200):
    head = call(path.rsplit('/', 1)[0], None, actor)[1]
    request = dict(data, release_id=head['release_id'], expected_version=head['version'],
                   request_id=f'cycle-request-{next(SEQ)}')
    code, result = call(path, request, actor)
    assert code == status, result
    return result


def assert_money(call, rec, dx, world, mid):
    # Independently sum signed bank rows by exact reference, including negative payouts.
    tables = world.events[mid]
    gross = {r['settlement_id']: r for _,r in tables['settlements']}
    packets = [call(rec+'/'+i['id'])[1] for i in call(rec)[1]['items']]
    assert len(packets) == len(gross)
    board = call(dx)[1]
    cases = {c['publication']['key']['business_id']:c for c in board['cases']}
    assert len(cases) == board['case_count'] and not board['pending']
    for p in packets:
        sid = p['key']['business_id']
        h = gross.pop(sid)
        links = {r['statement_line_id']:r['amount_vnd'] for _,r in tables['bank_statement']
                 if r['end_to_end_id'] and r['end_to_end_id']==h['bank_reference']}
        assert links == {e['row_id']:e['allocated_vnd'] for e in p['evidence'] if 'allocated_vnd' in e}
        gap = h['net_vnd'] - sum(links.values())
        assert (p['expected_vnd'],p['allocated_vnd'],p['open_vnd']) == (h['net_vnd'],sum(links.values()),gap)
        if gap:
            assert cases[sid]['publication'] == p and cases[sid]['work']['open_vnd'] == gap
            assert not cases[sid]['work']['posted']
        else:
            assert sid not in cases and p['disposition']=='matched'
    print('E2E',world.seed,mid,len(packets),Counter(p['disposition'] for p in packets))
    return next(c for c in cases.values() if c['work']['open_vnd']>1)


@pytest.mark.parametrize('seed',[77101,88237,439081])
def test_files_crash_schedule_and_review(tmp_path, monkeypatch, seed):
    from backend.api.reconciliation_cycle import Cycle
    monkeypatch.setenv('FINORA_VNPT','1')
    world = w.make_world(seed,profile=(2,1))
    mid,other = world.shops
    rec,dx = paths(mid)
    cfg = {mid:setup(world,mid)}
    clock = [world.end]
    def cut(point):
        if point=='published':
            raise OSError('power lost')
    with site(tmp_path,world,'flow',web=True) as (api,call):
        manual(api,call,world,mid,world.end)
        cycle = Cycle(api,cfg,clock=lambda:clock[0],checkpoint=cut)
        assert cycle.start() is None
        assert call(rec+'/run',{'run':True})[0]==503
        assert call(rec)[1]['items'] and not call(dx)[1]['cases']
    with site(tmp_path,world,'flow',web=True) as (api,call):
        monkeypatch.setenv('FINORA_RECONCILE_SECONDS','.08')
        cycle = Cycle(api,cfg,clock=lambda:clock[0])
        stop = cycle.start()
        try:
            wait_for(lambda:call(dx)[1].get('cases'))
        finally:
            stop()
        assert call(paths(other)[0])[1]['items']==[]
        assert call(rec+'/run',{'run':True,'shop_id':other})[0]==400
        assert call(rec+'/run',{'run':True})[0]==200
        case = assert_money(call,rec,dx,world,mid)
        path = dx+'/'+case['case_id']
        ref = case['scope']['period_ref']
        amount = case['work']['open_vnd']
        def credit(code, revision):
            when = world.end+timedelta(hours=3)
            line = f'{when:%d/%m/%Y %H:%M:%S},new-{seed},{amount},,{code}'
            return dict(bank(line),revision=revision,issued_at=when.isoformat())
        wrong = post(call,path+'/documents',credit(ref+'x',1))
        assert wrong['work']['open_vnd']==amount
        paid = post(call,path+'/documents',credit(ref,2))
        assert paid['work']['paid_later_vnd']==amount and paid['work']['open_vnd']==0
        post(call,path+'/documents',credit(ref,2))
        assign = dict(recipient=WHO,reviewer=REVIEW,note='Kiểm lại',version_no=paid['version_no'],
                      due_at=(world.end+5*w.DAY).isoformat())
        post(call,path+'/assign',assign)
        decision = dict(version_no=paid['version_no'],decision='approve',note='Đã xác minh')
        post(call,path+'/decision',decision,status=403)
        assert post(call,path+'/decision',decision,REVIEW)['status']=='APPROVED'
        dispute = dict(events=[dict(kind='dispute',refers='bank',note='Cần xác minh bên nhận')])
        assert post(call,path+'/events',dispute)['status']=='REOPENED'
        file = call(path)[1]
        assert len(file['decisions'])==1 and file['publication']==case['publication']
        assert call(path+'/dossier')[0]==200
        assert call(path,None,'ACC-KHOA')[0]==403
        assert call(dx)[1]['case_count']==len(call(dx)[1]['cases'])
        print('TRACE',json.dumps(dict(key=file['publication']['key'],revision=file['revision'],
              versions=len(file['versions']),status=file['status'],case_id=file['case_id'])))


def test_opt_in_advisors():
    from backend.financial_intelligence.reference_rank import rank
    from backend.investigation.text_triage import classify
    assert not rank(None, {}, [], {})
    assert classify(None, 'Không đủ căn cứ') is None


def test_real_channels_late_bank_and_due(tmp_path, monkeypatch):
    from backend.api.reconciliation_cycle import Cycle
    from backend.api.channel_sync import Sync
    from test_vnpt_channel_sync import connectors
    monkeypatch.setenv('FINORA_VNPT','1')
    world = w.make_world(110943,profile=(2,1))
    mid = world.shops[0]
    rec,dx = paths(mid)
    cfg = setup(world,mid)
    at = [world.end+2*w.DAY]
    started = time.monotonic()
    for lot in cfg['batches'].values():
        lot['due_at'] = (world.end+3*w.DAY).isoformat()
    with site(tmp_path,world,'late',web=True) as (api,call), mock_channels.running(w.channel_views(world,world.end)) as sim:
        register(api,mid)
        market,bank_channel = connectors(world,sim,mid)
        cycle = Cycle(api,{mid:cfg},clock=lambda:at[0]+timedelta(seconds=time.monotonic()-started))
        source = Sync(api,MACHINE,[market,bank_channel],clock=lambda:at[0]+timedelta(seconds=time.monotonic()-started))
        source.run(market, at[0])
        assert call(rec+'/run',{'run':True},MACHINE)[0] in (401,403)
        assert call(rec+'/run',{'run':True})[0]==200
        early = call(dx)[1]
        assert not early['cases'] and early['pending']
        assert all(i['open_vnd'] is None for i in early['pending'])
        monkeypatch.setenv('FINORA_RECONCILE_SECONDS','.08')
        monkeypatch.setenv('FINORA_CHANNEL_SECONDS','.13')
        stop, ingest = cycle.start(), source.start()
        try:
            wait_for(lambda:source.state(mid).get('through',{}).get(bank_channel.channel_id))
            wait_for(lambda:any(i['open_vnd'] is not None for i in call(dx)[1]['pending']))
            assert not call(dx)[1]['cases']
            at[0] += 3*w.DAY
            wait_for(lambda:call(dx)[1]['cases'])
        finally:
            ingest()
            stop()
        assert_money(call,rec,dx,world,mid)


def test_erp_alias_and_late_evidence(tmp_path,monkeypatch):
    from backend.api.reconciliation_cycle import Cycle
    monkeypatch.setenv('FINORA_VNPT','1')
    world=w.make_world(297203,profile=(2,))
    mid,=world.shops
    rec,dx=paths(mid)
    cfg=setup(world,mid)
    # Simulated issuer links one external identifier to one original obligation.
    sid=next(r['id'] for r in world.truth[mid] if r['gap']>1)
    cfg['batches'][sid]['erp'] = dict(source_system='books',external_case_id='local-case')
    with site(tmp_path,world,'mapped',web=True) as (api,call):
        cycle=Cycle(api,{mid:cfg},clock=lambda:world.end)
        manual(api,call,world,mid,world.end)
        assert call(rec+'/run',{'run':True})[0]==200
        before=call(dx)[1]
        case=next(c for c in before['cases'] if c['publication']['key']['business_id']==sid)
        body=dict(case['case'],source_system='books',external_case_id='local-case',request_id='erp-ack-123',
                  release_id=before['release_id'],expected_version=before['version'])
        body.pop('period_ref')
        for _ in range(2):
            status,out=call(dx,body)
            assert status==200 and out['case_id']==case['case_id'] and out['existing']
        assert call(dx,dict(body,received_amount=body['received_amount']+1))[0]==409
        assert call(dx)[1]['case_count']==before['case_count']
        assert not cycle.run(mid)['published']


def test_post_commit_text_off_error_and_retry(tmp_path,monkeypatch):
    from base64 import b64encode
    from backend.api.reconciliation_cycle import Cycle
    from backend.orchestrator import discrepancy_text
    monkeypatch.setenv('FINORA_VNPT','1')
    monkeypatch.setenv('FINORA_AI_MODE','off')
    world=w.make_world(700164,profile=(2,))
    mid,=world.shops
    rec,dx=paths(mid)
    with site(tmp_path,world,'notes',web=True) as (api,call):
        cycle=Cycle(api,{mid:setup(world,mid)},clock=lambda:world.end)
        manual(api,call,world,mid,world.end)
        assert call(rec+'/run',{'run':True})[0]==200
        case=call(dx)[1]['cases'][0]
        path=dx+'/'+case['case_id']
        data=b64encode('Xin xác nhận chưa hoàn tiền.'.encode()).decode()
        post(call,path+'/documents',dict(doc_type='NOTE',doc_key='query',data=data,
             file_name='note.txt',revision=1,issued_at=world.end.isoformat()))
        before_read = call(path)[1]['result']
        assert before_read['unexplained_vnd']==case['result']['unexplained_vnd']
        assert call(path+'/questions',{'read':True})[1]['calls']==0
        monkeypatch.setenv('FINORA_AI_MODE','live')
        class Down:
            def complete(self,*args,**kwargs):
                raise TimeoutError
        monkeypatch.setattr(discrepancy_text,'_client',Down)
        first=call(path+'/questions',{'read':True})[1]
        assert first['calls']==first['errors']==1
        again=call(path+'/questions',{'read':True})[1]
        assert again['cached']==1 and not again['calls']
        assert call(path)[1]['result']==before_read


def test_accounting_workspace_entry(tmp_path, monkeypatch):
    monkeypatch.setenv('FINORA_VNPT', '1')
    world = w.make_world(152310, profile=(1,))
    mid, = world.shops
    with site(tmp_path, world, 'workspace', web=True) as (_, call):
        code, body = call(f'/api/merchants/{mid}/view', None, REVIEW)
        assert code == 200
        assert list(body['stores']) == [mid]
        assert call(f'/api/merchants/{mid}/view', None, 'ACC-UNKNOWN')[0] in (401, 403)


@pytest.mark.parametrize('kind',['authorized','unconfirmed','invalid','off_period','compensation','compensation_exact','compensation_alias','fuzzy'])
def test_structured(tmp_path,monkeypatch,kind):
    from backend.api.reconciliation_cycle import Cycle
    monkeypatch.setenv('FINORA_VNPT','1')
    world=w.make_world(894105,profile=(2,))
    mid,=world.shops
    events=world.events[mid]
    header=events['settlements'][0][1]
    sid=header['settlement_id']
    bank=next(r for _,r in events['bank_statement'] if r['end_to_end_id']==header['bank_reference'])
    bid=bank['statement_line_id']
    order=events['sales_orders'][0][1]
    payment=events['payments'][0][1]
    assert order['order_id']==payment['order_id']
    order['channel_order_ref']='ORD-0942'
    payment['provider_order_ref']='TXN-000943' if kind=='invalid' else 'TXN-000942'
    for _,r in events['settlement_lines']:
        if r['settlement_id']==sid: r['channel_order_ref']=order['channel_order_ref']
    header['bank_reference']='PAY-887221'
    bank['end_to_end_id']={'compensation_alias':'REM-00887221','fuzzy':'PAY-88722'}.get(kind, header['bank_reference'])
    cfg=setup(world,mid)
    rule=dict(rule_id='policy-v2',source_id='payments',source_account=cfg['account'],shop_id=mid,
        known_at=world.start.isoformat(),valid_from=world.start.isoformat(),valid_to=world.end.isoformat(),
        op='numeric_alias',value={'source':'TXN-','target':'ORD-'},provider='SHOPEE')
    cfg.update(order_rules=[] if kind=='unconfirmed' else [rule],
       rules=[dict(rule,source_id='bank_statement',value={'source':'REM-','target':'PAY-'})],
       review_limits=dict(days=5,absolute_vnd=2,bps=10,cap_vnd=1000,min_similarity=70))
    if kind.startswith('compensation'): cfg['compensations']=[bid]
    if kind in ('off_period','compensation'): cfg['bank_periods'][bid]='different'
    rec,dx=paths(mid)
    with site(tmp_path,world,'options',web=True) as (api,call):
        cycle=Cycle(api,{mid:cfg},clock=lambda:world.end)
        manual(api,call,world,mid,world.end)
        code,resp=call(rec+'/run',{'run':True})
        assert code==200,resp
        item=next(r for r in call(rec)[1]['items'] if r['key']['business_id']==sid)
        p=call(rec+'/'+item['id'])[1]
        cases=[r for r in call(dx)[1]['cases'] if r['publication']['key']==item['key']]
        print(kind,p['disposition'],p['reason'],p['allocated_vnd'],p['open_vnd'],len(cases),len(p['alternatives']))
        if kind in ('authorized','compensation_exact'):
            assert p['disposition']=='matched' and not cases
        else:
            assert p['disposition']=='investigate' and len(cases)==1
            if kind in ('unconfirmed','invalid'):
                assert p['reason']=='order_conflict'
                code, dossier = call(dx+'/'+cases[0]['case_id']+'/dossier')
                assert code == 200 and dossier['plan']['stop_reason']=='HUMAN_REVIEW'
                assert dossier['plan']['question']['owner']=='Đối tác'
                assert 'Đã giải thích đủ' not in dossier['text']
                assert sid in dossier['text'] and p['alternatives'][0]['row_id'] in dossier['text']
            else:
                assert p['allocated_vnd']==0 and p['open_vnd']==header['net_vnd']
                assert any(r.get('review_only') for r in p['alternatives'])==(kind=='fuzzy')


@pytest.mark.parametrize('fault,check', [
    ('missing_id','missing_charge_id'),
    ('failed','payment_status'),
    ('missing_payment','payment_identity'),
    ('missing_order','payment_identity'),
])
def test_balanced_batch_without_a_supported_sale(tmp_path, monkeypatch, fault, check):
    """The statement can be fully paid while a sale still needs an accountant."""
    from backend.api.reconciliation_cycle import Cycle
    monkeypatch.setenv('FINORA_VNPT','1')
    world = w.make_world(498613, profile=(2,))
    mid, = world.shops
    events = world.events[mid]
    payment = events['payments'][0][1]
    sale = next(r for _,r in events['settlement_lines'] if r['line_type']=='sale'
                and r['provider_txn_id']==payment['provider_txn_id'])
    sid = sale['settlement_id']
    if fault=='missing_id':
        sale['provider_txn_id']=''
    if fault=='failed':
        payment['status']='failed'
    if fault=='missing_payment':
        events['payments'].pop(0)
    if fault=='missing_order':
        events['payments'].pop(0)
        events['sales_orders']=[x for x in events['sales_orders'] if x[1]['order_id']!=payment['order_id']]
    rec, dx = paths(mid)
    with site(tmp_path,world,'unsupported',web=True) as (api,call):
        Cycle(api,{mid:setup(world,mid)},clock=lambda:world.end)
        manual(api,call,world,mid,world.end)
        assert call(rec+'/run',{'run':True})[0]==200
        item = next(x for x in call(rec)[1]['items'] if x['key']['business_id']==sid)
        packet = call(rec+'/'+item['id'])[1]
        assert packet['open_vnd']==0 and packet['expected_vnd']==packet['allocated_vnd']
        assert packet['disposition']=='investigate'
        assert any(a['row_id']==sale['line_id'] and check in a.get('checks',[]) for a in packet['alternatives'])
        row, = [c for c in call(dx)[1]['cases'] if c['publication']['key']==packet['key']]
        path = dx+'/'+row['case_id']
        dossier = call(path+'/dossier')[1]
        assert dossier['plan']['stop_reason']=='HUMAN_REVIEW'
        assert sale['line_id'] in dossier['text'] and not dossier['work']['posted']
        denial = post(call,path+'/decision',dict(decision='approve',version_no=row['version_no'],note='Kiểm tra'),
                  REVIEW,status=409)
        assert 'liên kết giao dịch' in denial['message']
        assert not call(path)[1]['decisions']
