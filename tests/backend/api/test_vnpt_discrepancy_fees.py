"""Processing charges must never change what the underlying statement explains."""
from base64 import b64encode

from test_vnpt_discrepancy_api import AT, DX, HEADER, SCOPED, post_dx
from tests_vnpt_site import site  # noqa: F401


def statement(*lines, key='partner'):
    raw = '\n'.join([HEADER + ',Mã tham chiếu', *lines]) + '\n'
    return dict(doc_type='PARTNER_STATEMENT', doc_key=key, file_name='fees.csv',
                data=b64encode(raw.encode()).decode(), issued_at=AT)


def test_unverified_charge_never_counts_as_checked_or_zero(site):
    cid = post_dx(site, SCOPED)['case_id']
    post_dx(site, statement(f'O1,L1,payment_fee,-1350,completed,{AT},T1'), f'/{cid}/documents')
    file = site('GET', DX + '/' + cid)[1]
    assert file['result']['explained_vnd'] == 1350
    assert 'fee_check' in file
    check = file['fee_check']
    assert check['signed_vnd'] is None and check['absolute_vnd'] is None
    row, = check['orders']
    assert row['actual_vnd'] == 1350 and row['expected_vnd'] is None
    assert row['difference_vnd'] is None and row['reason'] == 'missing_order'
    assert row['line_ids'] == ['L1'] and row['document_ids'] == [file['documents'][0]['doc_id']]


def order(oid, amount=80000, paid_at='2026-11-03T17:00:00Z', method='MAC_DINH'):
    return dict(order_id=oid, amount_vnd=amount, paid_at=paid_at, method=method,
                provider='partner', document_id='orders-01')


def term(cid='DK-01', **fields):
    from types import SimpleNamespace
    return SimpleNamespace(**dict(dict(contract_id=cid, percent_bps=110, fixed_fee_vnd=0,
                                       min_vnd=None, max_vnd=None, payment_fee_bps=0), **fields))


class TestPolicy:
    """Only v1 dependencies are substituted. Never price an order in the test."""
    from tests_vnpt import MID as merchant_id
    policy_id = 'test-policy'
    status = 'resolved'
    candidates = (term(),)

    def resolve(self, merchant_id, provider, method, on, known_at=None):
        from backend.policy_catalog import Resolution
        assert merchant_id == self.merchant_id and provider == 'partner'
        assert method == 'MAC_DINH' and known_at
        return Resolution(self.status, self.candidates)


def test_order_snapshot_scope_resolution_and_amendment():
    from datetime import date
    from types import SimpleNamespace
    from backend.orchestrator import discrepancy_fees as fees
    from tests_vnpt import MID

    class Policy(TestPolicy):
        def resolve(self, merchant_id, provider, method, on, known_at=None):
            assert on == date(2026, 11, 4) and known_at == AT
            return super().resolve(merchant_id, provider, method, on, known_at)

    def price(amount_vnd, percent_bps, fixed_vnd=0, min_vnd=None, max_vnd=None):
        assert (amount_vnd, percent_bps, fixed_vnd, min_vnd, max_vnd) == (80000, 110, 7, 500, 950)
        return 887

    policy = Policy()
    policy.candidates = (term('term-A', fixed_fee_vnd=7, min_vnd=500, max_vnd=950),)
    state = dict(ctx=SimpleNamespace(merchant_id=MID, policy=policy), processing_fee=price)
    rows = [dict(summary=dict(case=SCOPED))]
    change = dict(at=AT)
    assert fees.attach(rows, change, dict(orders=[order('O1')], revision=1), state)
    quote, = change['fee_evidence']['quotes']
    assert quote['contract_id'] == 'term-A' and quote['expected_vnd'] == 887 and not quote['reason']
    rows.append(dict(change, summary=rows[0]['summary']))
    policy.candidates = (term(), term('DK-02'))
    for status in ('conflict', 'resolved'):
        policy.status = status
        updated = dict(at=AT)
        fees.refresh(rows, updated, SCOPED, state)
        q, = updated['fee_evidence']['quotes']
        assert q['reason'] == 'conflict' and q['expected_vnd'] is None
    assert quote['expected_vnd'] == 887


def test_mixed_fee_signs_missing_terms_revision_and_withdrawal(site, monkeypatch):
    from backend.orchestrator import discrepancy_fees as fees

    policy = TestPolicy()
    monkeypatch.setattr(fees, 'dependencies', lambda state: (policy, lambda *args, **kwargs: 880))
    cid = post_dx(site, dict(SCOPED, order_ids=['A', 'B']))['case_id']
    path = '/' + cid
    a = f'A,L1,payment_fee,-1000,completed,{AT},T1'
    b = f'B,L2,payment_fee,-760,completed,{AT},T2'
    other = f'B,L3,commission,-5000,completed,{AT},T2'
    charges = post_dx(site, statement(a, b, other), path + '/documents')
    assert charges['result']['explained_vnd'] == 6760
    orders = [order('A'), order('B')]

    def attach(revision, rows=orders, status=200):
        return post_dx(site, dict(orders=rows, revision=revision), path + '/fee-evidence', status)

    policy.status, policy.candidates = 'not_found', ()
    missing = attach(1)
    assert all(o['reason'] == 'not_found' for o in missing['fee_check']['orders'])
    assert missing['fee_check']['signed_vnd'] is None
    before = site('GET', DX + path)[1]
    policy.status, policy.candidates = 'resolved', (term(),)
    updated = attach(2)
    assert updated['result'] == missing['result'] == charges['result']
    assert updated['version_no'] == missing['version_no'] + 1
    assert attach(2)['existing'] and attach(1)['existing']
    after = site('GET', DX + path)[1]
    assert after['versions'][:-1] == before['versions']
    check = after['fee_check']
    assert after['versions'][-1]['fee_check'] == check
    assert check['signed_vnd'] == 0 and check['absolute_vnd'] == 240
    assert check['differences_vnd'] == {'A': 120, 'B': -120}
    assert check['checked'] == 2 and check['unchecked'] == 0
    assert check['orders'][1]['line_ids'] == ['L2']
    attach(3, [order('C')], 400)
    attach(3, [order('B'), order('B')], 400)
    attach(3, [dict(order('A'), expected_vnd=0)], 400)
    attach(3, [order('A', amount=True)], 400)
    attach(3, [order('A', paid_at='2026-11-01T00:00:00')], 400)
    attach(2, [order('A', amount=7000)], 409)
    revised = post_dx(site, statement(b, other), path + '/documents')['fee_check']
    assert revised['orders'][0]['actual_vnd'] is None
    assert revised['orders'][0]['reason'] == 'missing_payment_fee'
    assert revised['signed_vnd'] == -120 and revised['unchecked'] == 1


def test_c3_public_http_with_order_evidence_then_late_amendment(site, monkeypatch):
    import csv
    import json
    import pytest
    from tests_vnpt import ROOT
    from tests_vnpt_discrepancy_samples import replay
    from backend.orchestrator import discrepancy_fees as fees

    sample = ROOT / 'datasets/vnpt/public-cases/C3-M1'
    if not sample.is_dir():
        pytest.skip('Public examples are outside the submission')
    step, = replay(site, sample)
    case = step['file']
    path = '/' + case['case_id']
    folder = sample / 'input/t0'
    manifest = {doc['loai_chung_tu']: doc for doc in json.loads((folder / 'muc_luc.json').read_text())}
    source = manifest['DON_HANG']
    with (folder / source['tep']).open(encoding='utf-8-sig') as stream:
        orders = [dict(order(row['Mã đơn'], int(row['Tiền dự kiến nhận trước phí']),
                             row['Thanh toán lúc'], row['Phương thức']), document_id=source['ma_chung_tu'])
                  for row in csv.DictReader(stream)]
    with (folder / manifest['HOP_DONG']['tep']).open(encoding='utf-8-sig') as stream:
        clause, = csv.DictReader(stream)
    policy = TestPolicy()
    policy.candidates = (term(clause['Mã điều khoản'], percent_bps=int(clause['Phí (bps)'])),)
    # Independent test answers at the pricing boundary, no arithmetic in the HTTP adapter.
    quoted = {39000: 429, 106000: 1166, 105000: 1155, 170000: 1870, 482000: 5302, 703000: 7733, 800000: 8800}
    monkeypatch.setattr(fees, 'dependencies', lambda state: (policy, lambda amount, *a, **kw: quoted[amount]))
    post_dx(site, dict(revision=1, orders=orders), path + '/fee-evidence')
    before = site('GET', DX + path)[1]
    check = before['fee_check']
    assert check['differences_vnd'] == {'WEB-7019130': 4000}
    assert check['signed_vnd'] == check['absolute_vnd'] == 4000
    assert check['checked'] == 7 and check['unchecked'] == 0
    assert before['result'] == case['result']
    assert before['result']['explained_vnd'] == 276455
    row, = (r for r in check['orders'] if r['difference_vnd'])
    assert (row['actual_vnd'], row['expected_vnd'], row['contract_id']) == (12800, 8800, 'DK-01')
    assert row['line_ids'] == ['L46051528'] and row['document_ids']
    print(json.dumps(dict(order=row, checked=check['checked'], differences_vnd=check['differences_vnd'],
                          explained_vnd=case['result']['explained_vnd']), ensure_ascii=False))
    policy.candidates = (term('amendment', received_at=AT, min_vnd=900),)
    quoted[39000] = 900
    post_dx(site, dict(revision=2, orders=orders), path + '/fee-evidence')
    after = site('GET', DX + path)[1]
    assert after['versions'][:-1] == before['versions']
    assert after['result'] == before['result']
    assert after['fee_check']['differences_vnd'] == {'SO5334881': -471, 'WEB-7019130': 4000}


def test_disputed_or_incompatible_charges_do_not_create_overcharges(site, monkeypatch):
    from backend.orchestrator import discrepancy_fees as fees
    policy = TestPolicy()
    monkeypatch.setattr(fees, 'dependencies', lambda state: (policy, lambda *args, **kwargs: 880))
    path = '/' + post_dx(site, dict(SCOPED, basis='net'))['case_id']
    post_dx(site, dict(revision=1, orders=[order('O1')]), path + '/fee-evidence')
    first = post_dx(site, statement(f'O1,L1,payment_fee,-980,completed,{AT},T'), path + '/documents')
    assert first['result']['explained_vnd'] == 0 and first['fee_check']['signed_vnd'] == 100
    dispute = dict(events=[dict(kind='dispute', refers='partner')])
    updated = post_dx(site, dispute, path + '/events')
    assert updated['fee_check']['signed_vnd'] is None
    assert updated['fee_check']['orders'][0]['reason'] == 'disputed_charge'
    conflicting = statement(f'O1,L2,payment_fee,-900,completed,{AT},T', key='second')
    conflict = post_dx(site, conflicting, path + '/documents')['fee_check']
    assert conflict['orders'][0]['reason'] == 'conflicting_charges'
    assert conflict['orders'][0]['line_ids'] == ['L1', 'L2']


def test_only_trusted_merchant_policy_can_price_a_charge(monkeypatch):
    from types import SimpleNamespace
    import pytest
    from backend.common import money
    from backend.orchestrator import discrepancy_fees as fees
    from tests_vnpt import MID

    rows = [dict(summary=dict(case=SCOPED))]
    request = dict(revision=1, orders=[order('O1')])
    policy = TestPolicy()
    state = dict(ctx=SimpleNamespace(merchant_id=MID, policy=policy))
    monkeypatch.delattr(money, 'processing_fee', raising=False)
    change = dict(at=AT)
    assert fees.attach(rows, change, request, state)
    quote, = change['fee_evidence']['quotes']
    assert quote['expected_vnd'] is None and quote['reason'] == 'fee_service_unavailable'
    policy.merchant_id = 'OTHER'
    with pytest.raises(PermissionError):
        fees.attach(rows, dict(at=AT), request, state)
