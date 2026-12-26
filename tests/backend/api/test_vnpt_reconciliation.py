"""Independent signed amounts and links, including the reference handoff and changed clocks."""
from copy import deepcopy
import json
import os
from pathlib import Path
import pytest
from tests_vnpt import MID
from test_vnpt_source_import import session

START='2026-11-15T10:02:17+07:00'
EARLY='2026-11-16T10:05:00+07:00'
DUE='2026-11-17T11:30:00+07:00'
LATE='2026-11-18T11:30:00+07:00'
ACCOUNT='settlement-A'
SOURCES=('settlements','settlement_lines','bank_statement')


def coverage(at=DUE):
    return [dict(source_id=s,complete=True,through=at) for s in SOURCES]


def row(source,key,**kw):
    return dict(shop_id=MID,source_account=ACCOUNT,currency='VND',origin_period='2026-11',
                source_id=SOURCES[source],row_id=key,revision=1,at=START,**kw)


def lot(sid='K',ref='LOT-007',total=600000,paid=(240000,358000)):
    return [row(0,sid,reference=ref,net_vnd=total,due_at=DUE),
            *[row(1,sid+str(i),settlement_id=sid,amount_vnd=v,line_type='sale')
              for i,v in enumerate((total//2,total//3,total-total//2-total//3))],
            *[row(2,sid+'B'+str(i),reference=ref,amount_vnd=v) for i,v in enumerate(paid)]]


def rule(op='prefix',value='LOT-',**kw):
    return dict(dict(shop_id=MID,source_account=ACCOUNT,source_id=SOURCES[2],rule_id='spec-v2',
                     known_at=START,valid_from=START,valid_to=DUE,op=op,value=value),**kw)


def calc(rows,at=DUE,cov=None,**kw):
    from backend.financial_intelligence.reconciliation import reconcile
    return reconcile(MID,ACCOUNT,rows,coverage(at) if cov is None else cov,at,**kw)


def one(*args,**kw):
    p,=calc(*args,**kw)['packets']
    return p


def test_lot_exact_cents_signed_and_no_invented_fees():
    rows=lot()
    p=one(rows)
    assert (p['expected_vnd'],p['received_vnd'],p['allocated_vnd'],p['open_vnd'])==(600000,598000,598000,2000)
    assert p['disposition']=='investigate'
    assert [e['allocated_vnd'] for e in p['evidence'] if e['source_id']==SOURCES[2]]==[240000,358000]
    assert one(rows[::-1])==p
    assert one(rows+rows)==p
    assert one(lot(total=599999,paid=(600000,)))['open_vnd']==-1
    assert one(lot(total=-21,paid=(-21,)))['disposition']=='matched'
    assert one(lot(total=0,paid=()))['disposition']=='matched'
    assert one(lot(total=0,paid=(1,)))['disposition']=='investigate'
    a,b=calc(lot('A','a',100,(101,))+lot('B','b',100,(99,)))['packets']
    assert a['open_vnd']==-1 and b['open_vnd']==1
    rows[1]['amount_vnd']-=1
    rows[2]['amount_vnd']+=1
    rows[1]['expected_vnd']=300000
    rows[2]['expected_vnd']=200000
    assert one(rows)['reason']=='line_conflict'


def test_no_evidence_for_fee_or_reversal():
    rows=lot(total=100,paid=(110,-10))
    assert one(rows)['disposition']=='investigate'
    rows[-1]['reversal_of']=rows[-2]['row_id']
    assert one(rows)['disposition']=='matched'
    assert one(rows+[dict(rows[-1],row_id='R',amount_vnd=-101)])['disposition']=='investigate'
    fee=row(1,'F',settlement_id='K',line_type='payment_fee',charge_id='T',amount_vnd=-5)
    rows[0]['net_vnd']=90
    assert one(rows+[fee,dict(fee,row_id='F2')])['reason']=='duplicate_fee'
    assert one(rows+[fee])['reason']=='lot_total'
    assert one(rows+[fee],cov=coverage()[:-1])['disposition']=='investigate'


def test_scope_missing_schema_and_clock():
    rows=lot()
    for bad in [dict(currency='USD'),dict(source_account='elsewhere'),dict(shop_id='elsewhere')]:
        with pytest.raises((ValueError,PermissionError)):
            calc(rows[:-1]+[dict(rows[-1],**bad)])
    for bad in [dict(revision=True),dict(row_id=''),dict(amount_vnd=1.5),dict(at='2026-11-16')]:
        with pytest.raises(ValueError):
            calc(rows[:-1]+[dict(rows[-1],**bad)])
    for bad in [dict(origin_period='2026-10'),dict(at=LATE),dict(at='2026-11-01T10:00:00+07:00')]:
        assert one(rows[:-1]+[dict(rows[-1],**bad)])['allocated_vnd']==240000
    assert one(rows,EARLY)['next_check_at']==DUE
    assert one(rows,DUE,coverage(EARLY))['disposition']=='missing_source'
    p=one(rows[:-2],DUE,coverage()[:-1])
    assert p['received_vnd'] is None and p['open_vnd'] is None and p['reason']
    assert one(rows[:-2])['open_vnd']==600000
    assert one([dict(rows[0],due_at=None),*rows[1:]])['disposition']=='missing_source'
    assert one([dict(rows[0],net_vnd=None),*rows[1:]])['expected_vnd'] is None
    del rows[-1]['reference']
    assert one(rows)['disposition']=='missing_source'


def test_rules_collisions_late_mapping_and_strict_compensation():
    rows=lot(paid=(600000,))
    rows[-1]['reference']='007'
    assert one(rows)['allocated_vnd']==0
    assert one(rows,rules=[rule()])['disposition']=='matched'
    assert rows[-1]['reference']=='007'
    for r in (rule(known_at=LATE),rule(valid_to=START,valid_from='2026-10-01T00:00:00Z'),rule(source_account='x')):
        assert one(rows,rules=[r])['allocated_vnd']==0
    assert one(rows,rules=[rule('mapping',{'007':'LOT-007'})])['allocated_vnd']==600000
    assert one(rows[:-1]+[dict(rows[-1],kind='compensation')],rules=[rule()])['allocated_vnd']==0
    for alternate in ('007','LOT-007'):
        both=rows+lot('Z',alternate,paid=())
        ps=calc(both,rules=[rule()])['packets']
        assert all(p['allocated_vnd']==0 and p['alternatives'] and p['disposition']=='investigate' for p in ps)
    a=lot(paid=(600000,))
    a[-1]['alternate_reference']='Other'
    assert all(p['allocated_vnd']==0 for p in calc(a+lot('Z','Other',paid=()))['packets'])


def test_grouped_credit_requires_proof_and_balances_every_vnd():
    rows=lot('X','A',100,())+lot('Y','B',70,())
    cash=row(2,'cash',amount_vnd=170,reference=None)
    assert calc(rows+[cash])['unallocated']
    cash.update(parts=[dict(settlement_id='X',amount_vnd=100),dict(settlement_id='Y',amount_vnd=70)])
    assert not any(p['allocated_vnd'] for p in calc(rows+[cash])['packets'])
    cash['allocation_ref']='DOC-7'
    result=calc(rows+[cash])
    assert [p['allocated_vnd'] for p in result['packets']]==[100,70] and not result['unallocated']
    for bad in (dict(amount_vnd=171),dict(reference='A'),dict(parts=[cash['parts'][0]]*2)):
        assert not any(p['allocated_vnd'] for p in calc(rows+[dict(cash,**bad)])['packets'])


def test_http_readback_replay_stale_revision_and_carry(session):
    from backend.financial_intelligence.reconciliation_store import publish
    path=f'/api/merchants/{MID}/reconciliations'
    def send(rows,at,cov=None):
        return publish(session.db,MID,ACCOUNT,rows,coverage(at) if cov is None else cov,at,
                       release_id=session.head['release_id'])
    def read(label,p,old=False):
        key=session.request('',path=path)['items']
        site=next(k for k in key if k['key']==p['key'])
        suffix='/'+site['id']+('/'+str(p['revision']) if old else '')
        actual=session.request(suffix,path=path)
        assert actual==p
        assert set(actual)==set(('schema_version key revision evidence_digest as_of due_at next_check_at '
            'coverage currency expected_vnd received_vnd allocated_vnd open_vnd disposition reason '
            'evidence rules_tried alternatives').split())
        assert actual['schema_version']==1 and actual['currency']=='VND' and actual['evidence_digest']
        for item in actual['evidence']:
            assert item['source_id'] and item['row_id'] and type(item['revision']) is int
        if folder:=os.getenv('FINORA_EXAMPLES'):
            Path(folder,label+'.json').write_text(json.dumps(dict(method='GET',path=path+suffix,
                status=200,response=actual),indent=2,ensure_ascii=False))
    rows=lot()
    early,=send(rows,EARLY)
    assert early['revision']==1 and early['disposition']=='wait' and early['open_vnd']==2000
    read('wait',early)
    session.restart()
    assert send(rows[::-1],EARLY)==[early]
    due,=send([],DUE)
    assert due['revision']==2 and due['key']==early['key'] and due['disposition']=='investigate'
    assert due['open_vnd']==2000
    read('investigate',due)
    read('wait-history',early,True)
    with pytest.raises(ValueError):
        send(rows,EARLY)
    missing,=send([],LATE,coverage(LATE)[:-1])
    assert missing['disposition']=='missing_source'
    read('missing_source',missing)
    later='2026-12-01T15:00:00+07:00'
    extra=dict(rows[-1],row_id='next',amount_vnd=2000,at=later,kind='compensation')
    done,=send([extra],later)
    assert done['key']==early['key'] and done['allocated_vnd']==600000 and done['disposition']=='matched'
    read('matched',done)
    update=dict(extra,amount_vnd=2011,revision=2)
    change,=send([update],'2026-12-02T12:00:00+07:00')
    assert change['disposition']=='review_change' and change['revision']==5
    read('review_change',change)
    assert send([extra],'2026-12-02T12:00:00+07:00')==[change]
    collision,=send([dict(update,amount_vnd=2001)],'2026-12-02T13:00:00+07:00')
    assert collision['disposition']=='review_change'
    variant=lot('C02','NEW-X',643781,(103309,540469))
    variant[0]['due_at']='2026-11-25T20:12:00+07:00'
    revised=send(variant,'2026-12-02T14:00:00+07:00')
    second=next(p for p in revised if p['key']['business_id']=='C02')
    assert second['open_vnd']==3 and second['revision']==1
    read('changed-input',second)
    session.request('',path=path,actor='unknown-actor',status=401)
    session.request('',path=path.replace(MID,'wrong-shop'),status=403)


def test_imported_source_adapter(tmp_path):
    from scripts.vnpt import channel_world as w
    from tests_vnpt_channel_site import site,manual
    from backend.financial_intelligence.reconciliation import from_snapshot,reconcile
    world=w.make_world(513,profile=(2,1))
    mid=world.shops[0]
    with site(tmp_path,world,'adapter',web=True) as (api,call):
        manual(api,call,world,mid,world.end)
        snap=api.binding(mid)[0].snapshot
        dues={r['id']:r['due'].isoformat() for r in world.truth[mid]}
        scope={(s,r.key):(ACCOUNT,'2026-12') for s in SOURCES for r in snap.records(s)}
        rows,cov=from_snapshot(snap,ACCOUNT,scope,dues)
        answer=reconcile(mid,ACCOUNT,rows,cov,world.end.isoformat())
        found={p['key']['business_id']:p for p in answer['packets']}
        assert set(found)==dues.keys()
        for x in world.truth[mid]:
            p=found[x['id']]
            assert p['expected_vnd']==x['net'] and p['open_vnd']==x['gap']
        scope.pop(next(iter(scope)))
        with pytest.raises(ValueError):
            from_snapshot(snap,ACCOUNT,scope,dues)


def test_order_reference_probes():
    from scripts.vnpt.channel_probes import scenarios,SEEDS
    from backend.financial_intelligence.reconciliation import resolve_reference
    specs={'display-prefix':('prefix','#'),'historical-prefix':('prefix','A-'),
           'width-six':('width',6),'case-insensitive':('casefold',True),'trim':('trim',True)}
    for seed in SEEDS:
        inputs,truth=scenarios(seed)
        for name,fixture in inputs.items():
            if 'destination' not in truth[name]:
                continue
            evidence=fixture['evidence']
            orders=fixture['tables']['sales_orders']
            payment=fixture['tables']['payments']['P']
            rules=[]
            for op in ('prefix','mapping'):
                if op in evidence:
                    rules.append(rule(op,evidence[op],source_id='payments'))
            if evidence.get('rule') in specs:
                rules.append(rule(*specs[evidence['rule']],source_id='payments'))
            source=dict(row(2,'pay',reference=payment.get('provider_order_ref')),source_id='payments')
            targets={k:v['channel_order_ref'] for k,v in orders.items()}
            report=resolve_reference(source,targets,DUE,rules,declared=payment.get('order_id'))
            assert report['target']==truth[name]['destination'],(name,report)
            assert report['original']==source['reference']


def test_unallocated_is_not_money_applied_to_a_lot(session):
    from backend.financial_intelligence.reconciliation_store import publish
    rows=lot(ref='K-12')
    for r in rows:
        r.update(source_account='provider-1',origin_period='2026-12',at='2026-12-23T09:00:00+07:00')
    at='2026-12-25T10:00:00+07:00'
    rows[0]['due_at']=at
    rows[-2]['row_id']='a'
    rows[-1]['row_id']='b'
    rows.append(dict(rows[-1],row_id='unassigned',amount_vnd=19,reference=None,related_id='K'))
    packet,=publish(session.db,MID,'provider-1',rows,coverage(at),at,release_id=session.head['release_id'])
    assert (packet['received_vnd'],packet['allocated_vnd'],packet['open_vnd'])==(598019,598000,2000)
    assert packet['key']['object_type']=='batch'
    path=f'/api/merchants/{MID}/reconciliations'
    item,=session.request('',path=path)['items']
    path+='/'+item['id']
    actual=session.request('',path=path)
    assert packet==actual
    if folder:=os.getenv('FINORA_EXAMPLES'):
        Path(folder,'unassigned.json').write_text(json.dumps(dict(method='GET',path=path,
            status=200,response=actual),indent=2))


def test_two_shops_no_fuzzy_join_and_stale_release(session):
    from backend.financial_intelligence.reconciliation_store import publish
    from backend.financial_intelligence.reconciliation import reconcile
    from backend.shared_state.errors import VersionConflict
    with pytest.raises(VersionConflict):
        publish(session.db,MID,ACCOUNT,lot(),coverage(),DUE,release_id='old')
    rows=[dict(r,shop_id='other') for r in lot(paid=(600000,))]
    assert reconcile('other',ACCOUNT,rows,coverage(),DUE)['packets'][0]['disposition']=='matched'
    assert session.request('',path=f'/api/merchants/{MID}/reconciliations')['items']==[]
    x=lot(paid=(600000,))
    x[-1]['reference']='LOT-07'
    assert one(x)['allocated_vnd']==0


def test_invalid_proof_and_no_guess_on_coverage():
    rows=lot()
    with pytest.raises(ValueError):
        one(rows,cov=coverage()+coverage())
    with pytest.raises(ValueError):
        one(rows,cov=[dict(c,complete=1) for c in coverage()])
    with pytest.raises(ValueError):
        one(rows,cov=coverage(LATE))
    with pytest.raises(ValueError):
        one(rows,rules=[rule(rule_id='')])
    with pytest.raises(ValueError):
        one(rows+[dict(rows[-1],amount_vnd=99)])
    assert one([dict(rows[0],gross_credit_vnd=600001,gross_debit_vnd=1),*rows[1:]])['reason']=='lot_total'


def test_pending_scope_and_verified_revision(session):
    from backend.financial_intelligence.reconciliation_store import publish
    from backend.common.canonical import digest
    db=session.db
    def send(rows,at,**kw):
        return publish(db,MID,ACCOUNT,rows,coverage(EARLY),at,release_id=session.head['release_id'],**kw)
    rows=lot()+lot('Z','B',100,(100,))
    _,z=send(rows,EARLY)
    b=rows[-1]
    new=dict(b,amount_vnd=101,revision=2)
    a,p=send([new],DUE)
    assert a['disposition']=='missing_source' and p['disposition']=='review_change'
    key=digest([b['source_id'],b['row_id']])
    changes={digest(new):new}
    approved={key:dict(actor='reviewer',pin=digest([b,changes]),selected=digest(new))}
    with pytest.raises(ValueError):
        send([],LATE,approved={key:dict(approved[key],pin='old')})
    current=send([],LATE,approved=approved)
    assert current[1]['open_vnd']==-1
    assert send([new],LATE,approved=approved)==current
    assert send([],LATE)==current


def test_no_double_spend_or_partial_group_and_reversal():
    a=lot('A','X',100,())
    b=lot('B','Y',100,())
    transfer=row(2,'bank',amount_vnd=200,reference=None,allocation_ref='proof',
                 parts=[dict(settlement_id='A',amount_vnd=100),dict(settlement_id='B',amount_vnd=100)])
    same=dict(transfer,row_id='second')
    result=calc(a+b+[transfer,same])
    assert all(p['allocated_vnd']==0 and p['disposition']=='investigate' for p in result['packets'])
    # With two identical independent credits, only an authoritative distinct ID allows both.
    payments=lot(total=30,paid=(10,20))
    for e in payments[-2:]:
        e['transaction_id']='same-bank-event'
    assert one(payments)['disposition']=='investigate'
    assert one(payments)['allocated_vnd']==0
    rows=lot(total=100,paid=(100,-100))
    rows[-1]['reversal_of']=rows[-2]['row_id']
    rows[-1]['related_id']='B'
    assert one(rows)['disposition']=='investigate'


def test_no_false_coverage_or_unproven_scope():
    rows=lot()
    assert one([dict(rows[0],net_vnd=None),*rows[1:]])['disposition']=='missing_source'
    rows[-1]['at']=LATE
    assert one(rows,LATE,coverage(DUE))['disposition']=='missing_source'
    rows=lot()
    del rows[-1]['reference']
    assert next(x for x in one(rows)['coverage'] if x['source_id']=='bank_statement')['complete'] is False
    with pytest.raises(ValueError):
        one(lot(),rules=[rule(),rule(value='other')])
    rows=lot(paid=(600000,))
    rows[-1]['reference']='007'
    rule1=rule()
    assert one(rows,rules=[rule1])['disposition']=='matched'
    assert one(rows,rules=[rule1])['evidence_digest']!=one(rows,rules=[rule(valid_to=LATE)])['evidence_digest']


def test_atomic_rollback_of_all_affected_keys(session,monkeypatch):
    from backend.financial_intelligence.reconciliation_store import publish
    db=session.db
    original=db.put_artifact
    def stop(*args,**kwargs):
        result=original(*args,**kwargs)
        if args[2]=='Reconciliation':
            raise OSError('interrupted')
        return result
    monkeypatch.setattr(db,'put_artifact',stop)
    with pytest.raises(OSError):
        publish(db,MID,ACCOUNT,lot()+lot('B','X'),coverage(),DUE,release_id=session.head['release_id'])
    assert not db.list_artifacts(MID,'Z3','ReconciliationLedger')
    assert not db.list_artifacts(MID,'Z3','Reconciliation')


def test_missing_start_duplicate_proofs_and_zero_net():
    rows=lot()
    cov=coverage()
    cov[-1]['start']=EARLY
    assert one(rows,cov=cov)['disposition']=='missing_source'
    for kind in ('sale','payment_fee'):
        a,b=lot('A','a',45,(45,)),lot('B','b',45,(45,))
        for r in (a,b):
            r[1].update(line_type=kind,charge_id='tx')
        assert all(p['disposition']=='investigate' for p in calc(a+b)['packets'])
    assert one(lot(total=0,paid=(17,-17)))['disposition']=='investigate'
    original=lot(paid=(600000,))
    extra=dict(original[-1],reference=None,related_id='K',transaction_id='T',amount_vnd=19)
    p=one(original+[dict(extra,row_id='1'),dict(extra,row_id='2')])
    assert p['received_vnd']==600000 and p['disposition']=='investigate'
    assert one(original+[dict(extra,row_id='1')])['disposition']=='investigate'


def test_first_seen_conflict_never_allocates(session):
    from backend.financial_intelligence.reconciliation_store import publish
    batch=lot()
    with pytest.raises(ValueError):
        publish(session.db,MID,ACCOUNT,batch+[dict(batch[-1],amount_vnd=360000)],coverage(),DUE,
                release_id=session.head['release_id'])
    assert not session.db.list_artifacts(MID,'Z3','Reconciliation')
