from test_vnpt_mei_api import post, run
from test_vnpt_mei_batch_api import batch, listed
from test_vnpt_mei_cases_api import LEDGER, NEW, SYNC, attach, file_of, full, new, verify
from tests_vnpt_site import site  # noqa: F401


def test_same_notices_different_requests(site):
    cid = new(site)
    code, out = post(site, '/mei/cases', **NEW)
    assert code == 200 and out['case_id'] == cid and out['existing']
    assert new(site, notices=NEW['notices'][::-1], title='Gửi lại') == cid
    assert new(site, notices=[NEW['notices'][0], dict(at='2026-12-10T08:00:05+07:00')]) != cid
    assert new(site, channel='BANK') != cid


def test_refund_reopens_until_new_verification(site):
    cid = full(site)
    assert run(site, cid)['result']['verdict'] == 'DOUBLE_CHARGE'
    assert verify(site, cid, 'DOUBLE_CHARGE')[0] == 200
    assert listed(site, cid)['status'] == 'VERIFIED'
    assert run(site, 'KN-01')['options']['learned'] == [cid + '-0001']
    assert attach(site, cid, 'REVERSALS', 'Mã giao dịch,Số tiền\nA2,750.000\n', **SYNC)[0] == 200
    for reason in ['NEW_EVIDENCE', 'ANSWER_CHANGED']:
        item = listed(site, cid)
        assert item['status'] == 'REOPENED' and item['next_step'] == 'PERSON'
        view = file_of(site, cid, '?replay=1')
        assert view['status'] == 'REOPENED' and view['challenge'] == reason and view['replay']['same']
        assert run(site, 'KN-01')['options']['learned'] == []
        assert file_of(site, 'KN-01', '?replay=1')['replay']['same']
        if reason == 'NEW_EVIDENCE':
            assert run(site, cid)['result']['verdict'] == 'REVERSED'
    assert verify(site, cid, 'REVERSED')[0] == 200
    assert listed(site, cid)['status'] == 'VERIFIED'
    assert run(site, 'KN-01')['options']['learned'] == [cid + '-0002']


def test_letter_and_confirmed_receipt_reopen(site):
    cid = full(site)
    run(site, cid)
    verify(site, cid, 'DOUBLE_CHARGE')
    path = f'/mei/cases/{cid}'
    receipt = post(site, path + '/receipts', typed=True)[1]['receipt_id']
    assert listed(site, cid)['status'] == 'VERIFIED'
    assert post(site, path + f'/receipts/{receipt}/confirm', amount_vnd=750000,
                at=NEW['notices'][0]['at'], txn_ref='A1')[0] == 200
    assert listed(site, cid)['status'] == 'REOPENED'
    assert run(site, cid)['result']['verdict'] == 'DOUBLE_CHARGE'
    assert listed(site, cid)['status'] == 'VERIFIED'
    assert post(site, path + '/letters', sender='SELLER', text='Đã kiểm tra chứng từ.')[0] == 200
    assert listed(site, cid)['status'] == 'REOPENED'


def test_batch_shares_only_identical_books_for_distinct_complaints(site):
    a, b, c = [new(site, channel=channel) for channel in ('VI', 'QR', 'ATM')]
    for cid, sync in [(a, SYNC), (b, dict(synced_to='2026-12-30T00:00:00+07:00')), (c, SYNC)]:
        assert attach(site, cid, 'LEDGER', LEDGER.format('Thất bại'), **sync)[0] == 200
    batch(site, cases=[a, b, c])
    assert 'shared_from' not in file_of(site, b)['runs'][0]['steps'][0]
    assert file_of(site, c)['runs'][0]['steps'][0]['shared_from'] == a


def test_a_letter_received_late_counts_even_when_written_earlier(site):
    cid = 'KN-05'
    run(site, cid)
    assert verify(site, cid, 'DOUBLE_CHARGE')[0] == 200
    assert post(site, f'/mei/cases/{cid}/letters', sample=True)[0] == 200
    assert listed(site, cid)['status'] == 'REOPENED'
