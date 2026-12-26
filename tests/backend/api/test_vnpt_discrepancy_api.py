import json
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from itertools import count

import pytest
from tests_vnpt import MID, ROOT
from tests_vnpt_site import BASE, WHO, open_api, site  # noqa: F401

DX = BASE + '/discrepancies'
OTHER = 'MCH-952'
REVIEWER = 'ACC-MAI'
AT = '2026-12-25T09:00:00+07:00'
CASE = dict(source_system='ERP', external_case_id='CL-01', external_version=1, channel='QR',
            currency='VND', basis='gross', expected_amount=1000000, received_amount=650000, as_of=AT)
SCOPED = dict(CASE, order_ids=['O1'])
HEADER = 'Mã đơn,Mã dòng,Loại khoản,Số tiền,Trạng thái,Thời điểm'
FEE = f'O1,F,payment_fee,-200.000,Hoàn tất,{AT}'
REFUND = f'O1,R,refund,-100000,Hoàn tất,{AT}'
DROP = REFUND.replace('Hoàn tất', 'Hủy')
ADJUST = f'O1,A,adjustment,-150000,Hoàn tất,{AT}'


def doc(*lines, key='statement', kind='PARTNER_STATEMENT', name='bang.csv'):
    data = ('\n'.join([HEADER, *lines]) + '\n').encode()
    return dict(doc_type=kind, doc_key=key, file_name=name, data=b64encode(data).decode(), issued_at=AT)


APPROVE = dict(decision='approve', version_no=3, note='Đã kiểm tra')
IDS = count()


@contextmanager
def running(folder, monkeypatch):
    api, web, db = open_api(folder, monkeypatch, stores=((MID, 'owner'), (OTHER, 'owner')))

    def call(method, path, body=None, who=WHO):
        conn = HTTPConnection('127.0.0.1', web.server_address[1], timeout=20)
        try:
            conn.request(method, path, json.dumps(body) if body else None,
                         {'Content-Type': 'application/json', 'X-Finora-Principal': who})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()
    try:
        yield call
    finally:
        web.shutdown()
        web.server_close()
        db.close()


def post_dx(call, body, suffix='', status=200, who=WHO, mid=MID):
    base = BASE.replace(MID, mid)
    head = call('GET', base + '/overview', who=who)[1]
    request = dict(body, release_id=head['release_id'], expected_version=head['version'],
                   request_id=f'dx-request-{next(IDS)}')
    code, result = call('POST', base + '/discrepancies' + suffix, request, who=who)
    assert code == status, result
    if status in (400, 409):
        assert result['message']
    return result


def test_four_stages_restart_approval_and_reopen(tmp_path, monkeypatch):
    with running(tmp_path, monkeypatch) as call:
        case = post_dx(call, SCOPED)
        cid = case['case_id']
        assert cid.startswith('DX-') and len(cid) == 15 and case['version_no'] == 0
        path = '/' + cid
        t0 = post_dx(call, doc(FEE, REFUND), path + '/documents')
        post_dx(call, dict(APPROVE, version_no=1), path + '/decision', 400, REVIEWER)
        t1 = post_dx(call, doc(FEE, DROP), path + '/documents')
    with running(tmp_path, monkeypatch) as call:
        t2 = post_dx(call, doc(FEE, DROP), path + '/documents')
        t3 = post_dx(call, doc(ADJUST, key='bank', kind='BANK'), path + '/documents')
        stages = [t0, t1, t2, t3]
        assert [s['result']['unexplained_vnd'] for s in stages] == [50000, 150000, 150000, 0]
        assert [s['version_no'] for s in stages] == [1, 2, 2, 3] and t1['result'] == t2['result']
        assert t3['status'] == 'EXPLAINED'
        file = call('GET', DX + path)[1]
        assert len(file['events']) == 4 and len(file['versions']) == 3 and file['obligations'] == []
        assert file['versions'][1]['delta_by_cause']['REFUND'] == -100000
        assert file['versions'][2]['previous'] == 2
        post_dx(call, APPROVE, path + '/decision', 400)
        post_dx(call, dict(APPROVE, version_no=2), path + '/decision', 409, REVIEWER)
        assert post_dx(call, APPROVE, path + '/decision', who=REVIEWER)['status'] == 'APPROVED'
        back = post_dx(call, doc(key='bank', kind='BANK'), path + '/documents')
        assert back['status'] == 'REOPENED' and back['result']['unexplained_vnd'] == 150000
        file2 = call('GET', DX + path)[1]
        assert file2['versions'][:3] == file['versions'] and file2['reopened_by'] == [file2['events'][-1]['event_id']]
        assert file2['decisions'][0]['version_no'] == 3 and len(file2['rejections']) == 1


def test_external_retries_and_merchant_scope(tmp_path, monkeypatch):
    with running(tmp_path, monkeypatch) as call:
        a = post_dx(call, CASE)
        for _ in range(2):
            old = post_dx(call, CASE)
            assert old['existing'] and old['case_id'] == a['case_id']
        post_dx(call, dict(CASE, expected_amount=1000001), status=409)
        assert len(call('GET', DX)[1]['cases']) == 1
        b = post_dx(call, CASE, mid=OTHER)
        assert a['case_id'] != b['case_id']
        assert call('GET', DX.replace(MID, OTHER) + '/' + a['case_id'])[0] == 404
        new = post_dx(call, dict(CASE, external_version=3, expected_amount=1200000))
        assert new['result']['gap_vnd'] == 550000
        old = post_dx(call, dict(CASE, external_version=2))
        assert old['result'] == new['result'] and old['version_no'] == new['version_no']
        file = call('GET', DX + '/' + a['case_id'])[1]
        assert len(file['intakes']) == 3 and file['rejections'][0]['reason']
        post_dx(call, dict(CASE, external_version=2, received_amount=1), status=409)


def test_approval_race_and_last_author(site):
    cid = post_dx(site, SCOPED)['case_id']
    path = '/' + cid
    post_dx(site, doc(FEE, ADJUST), path + '/documents', who=REVIEWER)
    approve = dict(APPROVE, version_no=1)
    for who in (WHO, REVIEWER):
        post_dx(site, approve, path + '/decision', 400, who)
    head = site('GET', DX)[1]
    bodies = [dict(approve, request_id=f'concurrent-{n}', release_id=head['release_id'],
                   expected_version=head['version']) for n in range(2)]
    with ThreadPoolExecutor(2) as pool:
        codes = list(pool.map(lambda b: site('POST', DX + path + '/decision', b, who='ACC-KHOA')[0], bodies))
    assert sorted(codes) == [200, 409]
    assert len(site('GET', DX + path)[1]['decisions']) == 1


def test_net_intake_and_invalid_events(site):
    for change in [dict(currency='USD'), dict(external_version=True), dict(received_amount=1.0),
                   dict(merchant_id=OTHER), dict(basis='unknown'), dict(as_of='bad')]:
        assert next(iter(change)) in post_dx(site, dict(CASE, **change), status=400)['message']
    cid = post_dx(site, dict(SCOPED, basis='net'))['case_id']
    path = '/' + cid
    for batch in ([], [dict(kind='dispute', refers='missing')] * 101, [dict(kind='assert')],
                  [dict(amount_vnd=True)], [dict(kind='withdraw')]):
        post_dx(site, dict(events=batch), path + '/events', 400)
    out = post_dx(site, doc(FEE, DROP), path + '/documents')
    assert out['result']['unexplained_vnd'] == 350000
    out = post_dx(site, doc(FEE, REFUND), path + '/documents')
    assert out['result']['unexplained_vnd'] == 250000


def test_obligations_are_explicit_and_separate(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    out = post_dx(site, doc(FEE), path + '/documents')
    assert out['result']['unexplained_vnd'] == 150000
    post_dx(site, dict(obligations=[dict(scope='P1', principal=500000)]), path + '/events', 400)
    view = site('GET', DX + path)[1]
    assert view['obligations'] == [] and view['version_no'] == out['version_no']


def test_csv_and_strict_fields(site):
    from backend.data_integration.discrepancy_intake import read
    for key in CASE:
        with pytest.raises(ValueError, match=key):
            read({k: v for k, v in CASE.items() if k != key})
    csv = ','.join(CASE) + '\n' + ','.join(map(str, CASE.values())) + '\n'
    post_dx(site, dict(csv=csv + 'ERP,wrong\n'), status=400)
    assert site('GET', DX)[1]['cases'] == []
    out = post_dx(site, dict(csv=csv + csv.splitlines()[1].replace('CL-01', 'CL-02')))
    assert len(out['cases']) == 2
    assert len(site('GET', DX)[1]['cases']) == 2


def test_sample_and_reject(site):
    sample = json.loads((ROOT / 'datasets/vnpt/discrepancy-demo.json').read_text())
    path = '/' + post_dx(site, sample['case'])['case_id']
    for document in sample['stages']:
        out = post_dx(site, document, path + '/documents')
    assert out['version_no'] == 3 and out['result']['unexplained_vnd'] == 0
    result = post_dx(site, dict(APPROVE, decision='reject'), path + '/decision', who=REVIEWER)
    assert result['status'] == 'REJECTED'


def test_request_retries_keep_original_document(site):
    head = site('GET', DX)[1]
    body = dict(SCOPED, release_id=head['release_id'], expected_version=head['version'], request_id='dx-stable-id')
    code, received = site('POST', DX, body)
    assert code == 200 and site('POST', DX, body)[1]['existing']
    path = DX + '/' + received['case_id'] + '/documents'
    batch = dict(doc(FEE), release_id=head['release_id'], expected_version=received['version'], request_id='dx-events-id')
    assert site('POST', path, batch)[0] == 200
    code, retry = site('POST', path, batch)
    assert code == 200 and retry['version_no'] == 1
    batch.update(doc(ADJUST))
    assert site('POST', path, batch)[0] == 409


def test_new_evidence_races_approval(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    post_dx(site, doc(FEE, ADJUST), path + '/documents')
    head = site('GET', DX)[1]
    common = dict(release_id=head['release_id'], expected_version=head['version'])
    withdrawal = doc(FEE)
    with ThreadPoolExecutor(2) as pool:
        decision = pool.submit(site, 'POST', DX + path + '/decision',
                               dict(APPROVE, **common, version_no=1, request_id='approve-race'), REVIEWER)
        event = pool.submit(site, 'POST', DX + path + '/documents',
                            dict(withdrawal, **common, request_id='withdraw-race'))
        codes = decision.result()[0], event.result()[0]
    assert sorted(codes) == [200, 409]
    if codes[1] == 409:
        post_dx(site, withdrawal, path + '/documents')
    final = site('GET', DX + path)[1]
    assert final['status'] == ('REOPENED' if codes[0] == 200 else 'OPEN')
    assert final['result']['unexplained_vnd'] == 150000 and final['version_no'] == 2


def test_revised_basis_does_not_count_fees_twice(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    post_dx(site, doc(FEE, ADJUST), path + '/documents')
    post_dx(site, dict(APPROVE, version_no=1), path + '/decision', who=REVIEWER)
    revised = post_dx(site, dict(SCOPED, basis='net', expected_amount=800000, external_version=2))
    assert revised['status'] == 'REOPENED'
    assert [x['cause'] for x in revised['result']['by_cause']] == ['ADJUSTMENT'] and revised['result']['unexplained_vnd'] == 0
    assert site('GET', DX + path)[1]['versions'][0]['result']['explained_vnd'] == 350000
