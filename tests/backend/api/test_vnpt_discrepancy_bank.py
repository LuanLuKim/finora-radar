from base64 import b64encode

from test_vnpt_discrepancy_api import DX, FEE, SCOPED, doc, post_dx
from tests_vnpt_site import site  # noqa: F401

LATER = '2026-12-26T11:00:00+07:00'
HEADER = 'Ngày giao dịch,Mã giao dịch,Số tiền,Nội dung,Mã đối chiếu'
CREDIT = '26/12/2026 08:00:00,B,"100,000",,CL-01'


def bank(*rows, key='bank'):
    raw = '\n'.join([HEADER, *rows]).encode('utf-8-sig')
    return dict(doc(kind='BANK', key=key), data=b64encode(raw).decode(), issued_at=LATER)


def test_only_new_exact_period_credits_once(site):
    case = dict(SCOPED, evidence_refs=['prior'])
    path = '/' + post_dx(site, case)['case_id'] + '/documents'
    original = bank('25/12/2026 09:00:00,A,"650,000",,CL-01',
                    '26/12/2026 08:00:00,other,100000,CL-01,CL-011',
                    '26/12/2026 08:00:00,prior,100000,,CL-01',
                    '26/12/2026 08:00:00,fee,-100000,,CL-01',
                    '26/12/2026 08:00:00,interest,100000,CL-01,')
    t0 = post_dx(site, original, path)
    assert t0['version_no'] == 0 and not t0['open_leads']
    credit = bank(CREDIT, CREDIT, key='later')
    t1 = post_dx(site, credit, path)
    assert t1['result']['unexplained_vnd'] == 250000
    assert not t1['result']['by_cause'] and t1['result']['payments'][0]['covers'] == 'B'
    again = post_dx(site, credit, path)
    assert (again['version_no'], again['result']) == (1, t1['result'])
    overlap = post_dx(site, bank(CREDIT, CREDIT.replace(',B,', ',C,'), key='other'), path)
    assert overlap['result']['explained_vnd'] == 200000
    revised = post_dx(site, dict(case, as_of=LATER, external_version=2, received_amount=850000))
    assert revised['result']['unexplained_vnd'] == 150000 and not revised['result']['payments']


def test_credit_surplus_is_separate_from_excess_deductions(site):
    path = '/' + post_dx(site, SCOPED)['case_id'] + '/documents'
    post_dx(site, doc(FEE), path)
    out = post_dx(site, bank(CREDIT.replace('100,000', '175,000')), path)
    assert out['status'] == 'SURPLUS' and out['result']['surplus_vnd'] == 25000
    assert out['result']['unexplained_vnd'] == -25000 and not out['result']['conflicts']
    out = post_dx(site, doc(FEE.replace('200.000', '400.000')), path)
    assert 'OVER_EXPLAINED' in out['result']['conflicts']


def test_bank_correction_and_inconsistent_transaction(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    post_dx(site, bank(CREDIT), path + '/documents')
    clash = post_dx(site, bank(CREDIT.replace('100,000', '200,000'), key='b2'), path + '/documents')
    assert clash['status'] == 'CONFLICT' and clash['result']['explained_vnd'] == 0
    out = post_dx(site, bank(key='b2'), path + '/documents')
    assert out['result']['explained_vnd'] == 100000
    assert len(site('GET', DX + path)[1]['versions']) == 3
