from test_vnpt_discrepancy_api import (DX, SCOPED, FEE, DROP, REFUND, APPROVE, ADJUST,
                                       REVIEWER, doc, post_dx, running)
from tests_vnpt_site import site  # noqa: F401


def test_old_document_after_withdrawal_restart_and_approval(tmp_path, monkeypatch):
    original = doc(FEE, REFUND)
    cancellation = dict(doc(FEE, DROP), issued_at='2026-12-26T09:00:00+07:00')
    with running(tmp_path, monkeypatch) as send:
        path = '/' + post_dx(send, SCOPED)['case_id']
        for item, balance in [(original, 50000), (cancellation, 150000), (cancellation, 150000)]:
            assert post_dx(send, item, path + '/documents')['result']['unexplained_vnd'] == balance
    with running(tmp_path, monkeypatch) as send:
        late = post_dx(send, original, path + '/documents')
        assert late['result']['unexplained_vnd'] == 150000 and late['version_no'] == 2
        assert late['existing']
        post_dx(send, doc(ADJUST, key='other'), path + '/documents')
        post_dx(send, APPROVE, path + '/decision', who=REVIEWER)
        assert post_dx(send, original, path + '/documents')['status'] == 'APPROVED'
        assert len(send('GET', DX + path)[1]['documents']) == 3


def test_explicit_revision_collision_out_of_order_and_downgrade(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    send = path + '/documents'
    drop = dict(doc(FEE, DROP), revision=7)
    assert post_dx(site, drop, send)['version_no'] == 1
    assert post_dx(site, dict(doc(FEE, REFUND), revision=6), send)['existing']
    post_dx(site, dict(doc(FEE, REFUND), revision=7), send, 409)
    post_dx(site, doc(FEE, REFUND), send, 409)
    post_dx(site, dict(drop, revision=True), send, 400)
    view = site('GET', DX + path)[1]
    assert len(view['rejections']) == 2 and view['result']['unexplained_vnd'] == 150000
    assert post_dx(site, dict(doc(FEE, REFUND), revision=8), send)['version_no'] == 2


def test_equal_issue_time_cannot_replay_a_superseded_file(site):
    send = '/' + post_dx(site, SCOPED)['case_id'] + '/documents'
    for item in (doc(FEE, REFUND), doc(FEE, DROP), doc(FEE, REFUND, name='renamed.csv')):
        result = post_dx(site, item, send)
    assert result['result']['unexplained_vnd'] == 150000


def test_unreferenced_payment_fee_retains_type_for_fee_check(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    view = post_dx(site, doc(FEE), path + '/documents')
    assert view['fee_check']['orders'][0]['actual_vnd'] == 200000


def test_reordered_rows_cannot_revive_cancelled_amount(site):
    send = '/' + post_dx(site, SCOPED)['case_id'] + '/documents'
    post_dx(site, doc(FEE, REFUND), send)
    post_dx(site, doc(FEE, DROP), send)
    result = post_dx(site, doc(REFUND, FEE), send)
    assert result['result']['unexplained_vnd'] == 150000 and result['existing']


def test_withdrawal_cannot_be_removed_by_review(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    post_dx(site, doc(FEE, REFUND), path + '/documents')
    post_dx(site, doc(FEE, DROP), path + '/documents')
    event = site('GET', DX + path)[1]['events'][-1]
    assert event['kind'] == 'withdraw'
    post_dx(site, dict(event_digest=event['digest'], note='Sai'), path + '/resolve', 400, REVIEWER)


def test_ambiguous_manual_reinstatement_requires_human_and_source_revision(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    post_dx(site, doc(FEE, DROP), path + '/documents')
    out = post_dx(site, doc(FEE, REFUND), path + '/documents')
    assert out['status'] == 'CONFLICT' and out['provisional']
    current = site('GET', DX + path)[1]
    assert current['result'] == out['current_result']
    assert current['result']['unexplained_vnd'] == 150000
    assert 'AMBIGUOUS_REVISION' in current['result']['conflicts']


def test_omitted_line_and_omitted_credit_are_withdrawals_even_if_reencoded(site):
    from test_vnpt_discrepancy_bank import CREDIT, bank
    path = '/' + post_dx(site, SCOPED)['case_id'] + '/documents'
    post_dx(site, doc(FEE, ADJUST), path)
    post_dx(site, doc(FEE), path)
    assert post_dx(site, doc(ADJUST, FEE), path)['result']['unexplained_vnd'] == 150000
    post_dx(site, bank(CREDIT), path)
    post_dx(site, bank(), path)
    assert not post_dx(site, bank(CREDIT, CREDIT), path)['result']['paid_later_vnd']
