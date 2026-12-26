"""Explicit C gate. Preserve the public grader and compare its one new API observation separately."""
import csv
import json
from dataclasses import replace
from datetime import date
import pytest
from tests_vnpt_site import MID, site
from test_vnpt_discrepancy_samples import SAMPLES
from tests_vnpt_discrepancy_samples import replay, grade, compare
from test_vnpt_discrepancy_api import DX, post_dx, SCOPED, doc, AT
from backend.policy_catalog import ContractTerm, PolicySnapshot
from backend.orchestrator import discrepancies as dx, discrepancy_fees as fees
from backend.common.money import processing_fee
from backend.common.canonical import digest


def connect(site, monkeypatch, terms, time):
    policy = site.api.binding(MID)[0].policy
    active = replace(policy, contracts=tuple(terms), policy_id=digest(terms))
    assert type(active) is PolicySnapshot
    calls = []
    # Only the trusted server dependency selector and test clock are configured.
    def dependencies(state):
        assert state['ctx'].merchant_id == MID
        calls.append(active.policy_id)
        return active, processing_fee
    monkeypatch.setattr(fees, 'dependencies', dependencies)
    monkeypatch.setattr(dx, '_now', lambda: time)
    return calls


def read_csv(folder, entry):
    with (folder / entry['tep']).open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def attach(site, monkeypatch, folder, step):
    path = folder / 'input' / step['step']
    docs = {d['loai_chung_tu']: d for d in json.loads((path/'muc_luc.json').read_text())}
    if 'HOP_DONG' not in docs:
        return
    contract, source = docs['HOP_DONG'], docs['DON_HANG']
    # This format has a single statement issuer and no provider column.
    terms = [ContractTerm(r['Mã điều khoản'], MID, 'partner', 'partner', r['Phương thức'],
                date.fromisoformat(r['Hiệu lực từ'][:10]),
                date.fromisoformat(r['Hiệu lực đến'][:10]) if r['Hiệu lực đến'] else None,
                int(r['Phí (bps)']), int(r['Phí cố định']), 0, 0, 0, 0, 0,
                int(r['Phí tối thiểu']) if r['Phí tối thiểu'] else None,
                int(r['Phí tối đa']) if r['Phí tối đa'] else None, contract['nhan_luc'])
             for r in read_csv(path, contract)]
    orders = [dict(order_id=r['Mã đơn'], method=r['Phương thức'], provider='partner',
                   amount_vnd=int(r['Tiền dự kiến nhận trước phí']), paid_at=r['Thanh toán lúc'],
                   document_id=source['ma_chung_tu']) for r in read_csv(path, source)]
    called = connect(site, monkeypatch, terms, source['nhan_luc'])
    suffix = '/' + step['file']['case_id']
    post_dx(site, dict(orders=orders, revision=1), suffix+'/fee-evidence')
    status, current = site('GET', DX+suffix)
    assert status == 200 and called and current['result'] == step['file']['result']
    check = current['fee_check']
    assert check['checked'] == len(orders) and not check['unchecked']
    assert all(o['contract_id'] and o['expected_vnd'] is not None for o in check['orders'])
    step['file'] = current
    step['dossier'] = site('GET', DX+suffix+'/dossier')[1]
    step['skipped'] = [s for s in step['skipped'] if s not in (source['tep'], contract['tep'])]
    print('FEES', json.dumps(check, ensure_ascii=False))


@pytest.mark.parametrize('folder', sorted(SAMPLES.glob('C*-M*')), ids=lambda p:p.name)
def test_public(site, monkeypatch, folder):
    steps = list(replay(site, folder))
    for step in steps:
        attach(site, monkeypatch, folder, step)
        assert 'chưa có kế toán xác nhận' in str(step['dossier'])
    oracle = json.loads((folder/'expected.json').read_text())
    original = grade(steps, oracle)
    assert original['moc'].keys() == oracle['moc'].keys()
    for step in steps:
        name = step['step']
        fields = dict(original['moc'][name])
        assert set(oracle['cham']) <= fields.keys()
        if 'phi_lech' in fields:
            actual = dict(phi_lech=step['file']['fee_check']['differences_vnd'])
            fields['phi_lech'] = compare('phi_lech',actual,fields['phi_lech']['dap_an'])
        print('GRADE',json.dumps(dict(case=folder.name, time=name, cham=oracle['cham'], fields=fields,
                                      skipped=step['skipped']),ensure_ascii=False))
        assert all(item['ket_qua']=='đạt' for item in fields.values())


def test_real_amendment(site, monkeypatch):
    cid = post_dx(site,dict(SCOPED,order_ids=['X','Y']))['case_id']
    path = '/' + cid
    post_dx(site,doc(f'X,LX,payment_fee,-307,completed,{AT}',f'Y,LY,payment_fee,-1006,completed,{AT}'),
            path+'/documents')
    base = ContractTerm('T',MID,'rail','p','card',date(2026,11,4),None,100,7,0,0,0,0,0,
                        300,1000,'2026-11-04T00:00:00+07:00')
    later = replace(base,contract_id='U',supersedes='T',received_at='2026-12-26T00:00:00+07:00',
                    min_vnd=200,max_vnd=999)
    orders = [dict(provider='p',method='card',order_id=oid,amount_vnd=v,document_id='src',
                   paid_at='2026-11-03T17:00:00Z') for oid,v in [('X',9999),('Y',345678)]]
    def quote(i, terms, now):
        calls = connect(site, monkeypatch, terms, now)
        post_dx(site,dict(orders=orders,revision=i),path+'/fee-evidence')
        data = site('GET',DX+path)[1]
        assert calls
        return data['fee_check'], data['result']
    one, result = quote(1,[base,later],AT)
    assert [r['expected_vnd'] for r in one['orders']]==[307,1007]
    assert one['differences_vnd']=={'Y':-1}
    two, after = quote(2,[base,later],later.received_at)
    assert [r['expected_vnd'] for r in two['orders']]==[207,1006]
    assert two['differences_vnd']=={'X':100}
    three, conflict = quote(3,[base,later,replace(base,contract_id='V')],later.received_at)
    assert all(o['reason']=='conflict' and o['difference_vnd'] is None for o in three['orders'])
    assert three['signed_vnd'] is None and not three['checked']
    assert result == after == conflict and result['explained_vnd']==1313
    print('AMEND',one['differences_vnd'],two['differences_vnd'],three['signed_vnd'],result['explained_vnd'])
