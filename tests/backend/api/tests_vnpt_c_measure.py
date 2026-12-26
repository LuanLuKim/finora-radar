"""Paired A observations over HTTP and B over SQLite. No injected price, matcher or model."""
from collections import Counter
from base64 import b64encode
from math import ceil
from time import perf_counter_ns
import json
import pytest
from tests_vnpt_site import site, WHO
from tests_vnpt_c_bridge import Bridge
from test_vnpt_discrepancy_api import REVIEWER, APPROVE, AT, doc
from backend.investigation.discrepancy_next import next_sources
from backend.orchestrator import discrepancies as dx, discrepancy_text
from backend.common.canonical import digest
from scripts.vnpt import reconciliation_bench as bench

SCENARIOS=[
 ('BOOKS','MISSING_ENTRY','BOOKS','missing_entry'),
 ('BANK','REFUND','BANK','refund'),
 ('REFUND_LEDGER','REFUND','REFUND_LEDGER','refund'),
 ('PARTNER_ADJUSTMENTS','ADJUSTMENT','PARTNER_STATEMENT','adjustment'),
 ('COD_STATEMENT','COD_NOT_REMITTED','PARTNER_STATEMENT','cod_pending'),
 ('PARTNER_ADJUSTMENTS','NOT_DUE','PARTNER_STATEMENT','not_due'),
 ('PARTNER_ADJUSTMENTS','FEE',None,None)]
ORDER=['BOOKS','BANK','REFUND_LEDGER','PARTNER_ADJUSTMENTS','COD_STATEMENT']


def test_before_after_a():
    for seeds in (bench.SEEDS,(823431,374523)):
        groups=[g for seed in seeds for g in bench.controls(seed)]
        scores=bench.benchmark(groups)
        print('A_METRIC',json.dumps(dict(seeds=seeds,inputs=digest(groups),scores=scores)))
        assert scores['3']['fully_matched_correct']==scores['3']['matchable']
        assert all(not scores['3'][k] for k in ('wrong_match','wrong_money','wrong_links','double_spent','missed_gap'))


def episode(site,mode,i,group):
    source,cause,kind,line=SCENARIOS[i]
    gap=1817+i*73
    f=Bridge(site,(690000+gap,90000,600000,gap),f'e-{group}-{i}')
    p=f.packet(f.rows)
    second=f.packet([],1)
    third=f.packet([],2)
    assert p['open_vnd']==gap
    start=perf_counter_ns()
    receipt=f.send(p,order_ids=['ord'])
    cid=receipt['case_id']
    assert receipt['route']=='investigate' and cid
    maker=site.api.principal(WHO)
    checker=site.api.principal(REVIEWER)
    def read():
        return dx.case_file(f.store,f.state,cid)
    def send(op,body,actor=maker):
        v=read()
        request=dict(body,release_id=v['release_id'],expected_version=v['version'],request_id='request-'+str(v['version']))
        return op(f.store,f.state,actor,cid,request)
    prior=read()['result']['unexplained_vnd']
    assert prior==gap
    if group:
        letter=dict(doc(kind='CUSTOMER',key='question'),data=b64encode('Kiểm tra chứng từ'.encode()).decode(),
                    issued_at=f.clock(-1 if group==1 else 1))
        send(dx.add_document,letter)
        send(dx.resolve,dict(event_digest=read()['events'][-1]['digest'],note='Kiểm chứng từ'),checker)
    cost=0
    seen=[]
    while True:
        view=read()
        choice=next_sources(dict(view['result'],seen=seen),{},6-cost,strategy=mode,order=ORDER)
        if not choice['next']:
            break
        step=choice['next']['evidence_id']
        assert step not in seen
        seen.append(step)
        cost+=choice['next']['cost_units']
        if step==source:
            if kind:
                send(dx.add_document,doc(f'ord,L,{line},-{gap},completed,{AT}',kind=kind))
            else:
                f.send(second,additional_fee=f.fee(),order_ids=['ord'])
    r=view['result']
    exact=r['unexplained_vnd']==0 and [(e['cause'],e['amount_vnd']) for e in r['by_cause']]==[(cause,gap)]
    opened=False
    if exact:
        send(dx.decide,dict(APPROVE,version_no=view['version_no']),checker)
        if not kind:
            f.send(third,order_ids=['ord'])
            current=read()
            opened=current['status']=='REOPENED' and current['result']['unexplained_vnd']==gap
            assert opened
    elapsed=(perf_counter_ns()-start)/1e6
    assert exact or r['unexplained_vnd']==gap
    return dict(input=digest([p,second,third]),exact=exact,open=bool(r['unexplained_vnd']),
                wrong_stop=not exact and choice['stop_reason']=='ENOUGH_EVIDENCE',
                handed=view['work']['group']=='accounting',reopened=opened,ms=elapsed,
                cost=cost,seen=seen,stop=choice['stop_reason'],group=group,cause=cause)


@pytest.mark.parametrize('mode',['fixed','cheapest','value'])
def test_before_after_b(mode,site):
    rows=[episode(site,mode,i,g) for g in range(3) for i in range(len(SCENARIOS))]
    elapsed=sorted(r['ms'] for r in rows)
    summary={k:sum(r[k] for r in rows) for k in ('exact','open','wrong_stop','handed','reopened','cost')}
    summary.update(mode=mode,inputs=digest([r['input'] for r in rows]),questions=sum(len(r['seen']) for r in rows),
                   p50=elapsed[ceil(.50*len(rows))-1],p95=elapsed[ceil(.95*len(rows))-1])
    print('B_METRIC',json.dumps(dict(summary=summary,rows=rows)))
    assert not summary['wrong_stop'] and summary['handed']==len(rows)


@pytest.mark.parametrize('failure',['errors','invalid'])
def test_no_model_during_publish_or_replay(site,monkeypatch,failure):
    # Only inject provider failure at the transport boundary. Never supply an answer to A/B.
    calls=[]
    def transport(self,body,deadline):
        calls.append(1)
        if failure=='errors':
            raise TimeoutError
        return {'content':json.dumps(dict(document='other',quote='not in document',topic='refund'))}
    monkeypatch.setattr(discrepancy_text._Gemma,'_send',transport)
    monkeypatch.setenv('FINORA_AI_MODE','live')
    llm=discrepancy_text._Gemma('http://127.0.0.1:18679/v1','local-test','gemma')
    f=Bridge(site)
    p=f.packet(f.rows)
    cid=f.send(p)['case_id']
    def read():
        return discrepancy_text.read_new(f.store,f.state,cid,llm=llm)
    assert not calls and read()['calls']==0
    from test_vnpt_discrepancy_api import post_dx
    letter=dict(doc(kind='CUSTOMER'),data=b64encode('Xin kiểm tra khoản hoàn tiền'.encode()).decode())
    post_dx(site,letter,'/'+cid+'/documents')
    before=dx.case_file(f.store,f.state,cid)
    result=read()
    assert result[failure]==1 and not result['readings'] and result['fallbacks']=={failure:1}
    assert f.send(p)['existing'] and read()['calls']==0 and len(calls)==1
    assert dx.case_file(f.store,f.state,cid)==before
    print('PROVIDER_FAULT',failure,result['calls'],result['fallbacks'])
