import re

from test_vnpt_discrepancy_api import ADJUST, DROP, DX, FEE, REFUND, SCOPED, doc, post_dx
from tests_vnpt_site import site  # noqa: F401


def amounts(value):
    if isinstance(value, dict):
        for key, v in value.items():
            if key.endswith('_vnd') and type(v) is int:
                yield v
            yield from amounts(v)
    if isinstance(value, list):
        for child in value:
            yield from amounts(child)


def read(site, path, result):
    code, dossier = site('GET', DX + path + '/dossier')
    assert code == 200, dossier
    money = {int(s.replace('.', '')) for s in re.findall(r'(-?[\d.]+) đồng', dossier['text'])}
    assert money and money <= set(amounts(result))
    return dossier


def test_dossier_tracks_withdrawal_and_stops_after_completion(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    t0 = post_dx(site, doc(FEE, REFUND), path + '/documents')
    before = read(site, path, t0['result'])
    assert '50.000 đồng' in before['plan']['question']['text']
    assert 'Bảng điều chỉnh' in before['text'] and 'chưa gửi' in before['text']
    assert before['removed_line_ids'] == []
    t1 = post_dx(site, doc(FEE, DROP), path + '/documents')
    update = read(site, path, t1['result'])
    assert '150.000 đồng' in update['plan']['question']['text']
    assert 'hoàn' in update['text'].lower() and 'đã rút' in update['text'].lower()
    assert update['removed_line_ids'] == ['R']
    post_dx(site, doc(FEE, DROP), path + '/documents')
    assert site('GET', DX + path + '/dossier')[1] == update
    t3 = post_dx(site, doc(ADJUST, key='bank', kind='BANK'), path + '/documents')
    end = read(site, path, t3['result'])
    assert end['plan']['next'] is None and end['plan']['question'] is None
    assert end['plan']['stop_reason'] == 'ENOUGH_EVIDENCE'
    assert 'bank' in end['text'] and 'statement' in end['text']


def test_clash_requires_human_and_preserves_paired_amounts(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    post_dx(site, doc(REFUND), path + '/documents')
    other = doc(REFUND.replace('100000', '83000'), kind='REFUND_LEDGER', key='ledger')
    out = post_dx(site, other, path + '/documents')
    view = read(site, path, out['result'])
    plan = view['plan']
    assert plan['stop_reason'] == 'HUMAN_REVIEW' and not plan['next'] and not plan['ranking']
    for word in ('statement', 'ledger', '83.000 đồng', '100.000 đồng'):
        assert word in view['text']
    assert plan['question']['amount_vnd'] == 17000 and plan['question']['owner'] == 'Đối tác'
    assert site('GET', DX + '/unknown/dossier')[0] == 404


def test_case_count_and_explicit_refusal_of_self_approval(site):
    case = post_dx(site, SCOPED)
    post_dx(site, SCOPED)
    assert site('GET', DX)[1]['case_count'] == 1
    path = '/' + case['case_id']
    end = post_dx(site, doc(FEE, ADJUST), path + '/documents')
    request = dict(decision='approve', note='Kiểm tra', version_no=end['version_no'])
    assert post_dx(site, request, path + '/decision', 400)['error'] == 'independent_reviewer_required'


def test_pending_adjustment_waits_but_declined_refund_is_not_pending(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    request = doc(FEE, ADJUST.replace('Hoàn tất', 'Đang xử lý'), REFUND.replace('Hoàn tất', 'Từ chối'))
    out = post_dx(site, request, path + '/documents')
    view = read(site, path, out['result'])
    assert [w['source'] for w in view['plan']['waiting']] == ['PARTNER_ADJUSTMENTS']
    assert view['plan']['next']['evidence_id'] != 'PARTNER_ADJUSTMENTS'
    assert 'Cần chờ Đối tác' in view['text']
    assert len(out['open_leads']) == 1


def test_dispute_text_does_not_introduce_unsupported_money(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    post_dx(site, doc(FEE), path + '/documents')
    dispute = dict(kind='dispute', refers='statement', note='Nghe nói đã hoàn 53.000 đồng')
    out = post_dx(site, dict(events=[dispute]), path + '/events')
    view = read(site, path, out['result'])
    assert 'Phản bác' in view['text'] and view['plan']['next'] is None
