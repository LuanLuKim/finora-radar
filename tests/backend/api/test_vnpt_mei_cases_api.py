"""A complaint typed by a person: attach sources and a receipt, investigate, hand over, verify and score."""
from base64 import b64encode

import pytest
from test_vnpt_mei_api import post, run
from tests_vnpt import ROOT
from tests_vnpt_site import BASE, site  # noqa: F401

NEW = dict(title='Khách báo trừ hai lần', amount_vnd=750_000, account='ACC-77', partner_id='P01',
           notices=[dict(at='2026-12-10T08:00:00+07:00'), dict(at='2026-12-10T08:00:04+07:00')])
LEDGER = 'Mã giao dịch,Tài khoản,Số tiền,Thời điểm,Trạng thái\nA1,ACC-77,750.000,10/12/2026 08:00:00,Hoàn tất\nA2,ACC-77,750.000,10/12/2026 08:00:04,{}\n'
BILLS = 'Mã giao dịch;Mã hóa đơn;Kỳ\nA1;HD1;12/2026\nA2;{};12/2026\n'
SYNC = dict(synced_to='2026-12-31T00:00:00+07:00')


def new(site, **change):
    status, out = post(site, '/mei/cases', **{**NEW, **change})
    assert status == 200, out
    return out['case_id']


def attach(site, case, source, text, **more):
    return post(site, f'/mei/cases/{case}/sources', source=source, data=b64encode(text.encode()).decode(), file_name='tep.csv', **more)


def full(site, second='HD1', status='Hoàn tất'):
    case = new(site)
    for source, text, more in (('LEDGER', LEDGER.format(status), SYNC), ('REVERSALS', 'Mã giao dịch,Số tiền\n', SYNC),
                               ('ALLOCATION', BILLS.format(second), dict(period='2026-12'))):
        code, out = attach(site, case, source, text, **more)
        assert code == 200, out
    return case


def file_of(site, case, query=''):
    return site('GET', f'{BASE}/mei/cases/{case}{query}')[1]


def test_a_new_complaint_without_records_says_what_is_needed(site):
    out = run(site, new(site))
    assert out['result']['verdict'] is None and out['stop_reason'] == 'NO_SOURCE_LEFT'
    assert {m['source'] for m in out['result']['missing']} == {'LEDGER', 'BANK'}


@pytest.mark.parametrize('second, status, want', [('HD1', 'Hoàn tất', 'DOUBLE_CHARGE'), ('HD2', 'Hoàn tất', 'TWO_OBLIGATIONS'), ('HD1', 'Thất bại', 'NOTICE_REPEATED')])
def test_attached_files_decide_the_answer(site, second, status, want):
    out = run(site, full(site, second, status))
    assert out['result']['verdict'] == want
    assert out['result']['review_refund_vnd'] == (750_000 if want == 'DOUBLE_CHARGE' else 0)
    assert all('-v1-' in i for i in out['result']['decisive_ids'])


def test_a_corrected_file_is_a_new_version_and_the_old_run_can_be_rebuilt(site):
    case = full(site, 'HD2')
    assert run(site, case)['result']['verdict'] == 'TWO_OBLIGATIONS'
    assert attach(site, case, 'ALLOCATION', BILLS.format('HD1'), period='2026-12')[1]['version_no'] == 2
    again = run(site, case)
    assert again['result']['verdict'] == 'DOUBLE_CHARGE' and again['refutes'] == 1
    seen = file_of(site, case, '?replay=1')
    assert seen['replay']['same'] and [(s['source'], s['version_no']) for s in seen['sources']][-1] == ('ALLOCATION', 2)


def test_a_table_of_another_month_is_not_used(site):
    case = new(site)
    attach(site, case, 'LEDGER', LEDGER.format('Hoàn tất'), **SYNC)
    attach(site, case, 'REVERSALS', 'Mã giao dịch,Số tiền\n', **SYNC)
    attach(site, case, 'ALLOCATION', BILLS.format('HD1').replace('12/2026', '11/2026'), period='2026-11')
    out = run(site, case)
    assert out['result']['verdict'] is None and next(m for m in out['result']['missing'] if m['source'] == 'ALLOCATION')['status'] == 'STALE'


def test_bad_files_and_bad_complaints_are_refused_with_a_reason(site):
    case = new(site)
    for source, text, more in (('LEDGER', 'a,b\n1,2\n', SYNC), ('LEDGER', LEDGER.format('lạ'), SYNC), ('LEDGER', LEDGER.format('Hoàn tất'), {}),
                               ('LEDGER', LEDGER.format('Hoàn tất').replace('750.000', '7,5'), SYNC), ('ALLOCATION', BILLS.format('HD1'), dict(period='2026-13')),
                               ('NOPE', 'x', SYNC)):
        code, out = attach(site, case, source, text, **more)
        assert code == 400 and out.get('message'), (source, out)
    for change in (dict(amount_vnd=0), dict(notices=NEW['notices'][:1]), dict(partner_id=''), dict(notices=[dict(at='2099-01-01T00:00:00+07:00')] * 2),
                   dict(notices=[dict(at='2026-12-10T08:00:00')] * 2)):
        assert post(site, '/mei/cases', **{**NEW, **change})[0] == 400, change


def test_one_payment_split_over_two_bills_stays_open(site):
    case = full(site)
    attach(site, case, 'ALLOCATION', BILLS.format('HD1') + 'A2;HD9;12/2026\n', period='2026-12')
    assert run(site, case)['stop_reason'] == 'CONFLICT'


def test_a_receipt_is_confirmed_by_a_person_and_never_proves_a_charge(site):
    case = new(site)
    code, seen = post(site, f'/mei/cases/{case}/receipts', typed=True)
    assert code == 200 and seen['mode'] == 'typed'
    code, kept = post(site, f'/mei/cases/{case}/receipts/{seen["receipt_id"]}/confirm', amount_vnd=750_000, at='2026-12-10T08:00:04+07:00', txn_ref='A2')
    assert code == 200 and kept['matches'] is True
    assert run(site, case)['result']['verdict'] is None                       # a receipt alone decides nothing
    attach(site, case, 'LEDGER', LEDGER.format('Thất bại'), **SYNC)
    out = run(site, case)
    assert out['stop_reason'] == 'CONFLICT' and out['result']['missing']      # the receipt names an entry the ledger does not have
    code, other = post(site, f'/mei/cases/{case}/receipts', typed=True)
    other = post(site, f'/mei/cases/{case}/receipts/{other["receipt_id"]}/confirm', amount_vnd=1, at='2026-12-10T08:00:04+07:00', txn_ref='A3')[1]
    assert other['matches'] is False


def test_a_sample_receipt_is_read_as_a_fixture_and_a_bad_image_is_refused(site):
    out = post(site, '/mei/cases/KN-05/receipts', sample=True)[1]
    assert out['mode'] == 'fixture' and out['fields'] == dict(amount_vnd=500_000, at='2026-11-18T10:00:03+07:00', txn_ref='TX-KN-05-2')
    assert post(site, '/mei/cases/KN-05/receipts', data=b64encode(b'not an image').decode())[0] in (400, 503)
    assert post(site, '/mei/cases/KN-01/receipts', sample=True)[0] == 404


def test_handover_and_dossier_keep_the_facts(site):
    assert post(site, '/mei/cases/KN-02/handoff', to='Bộ phận hoàn tiền')[0] == 409       # nothing was investigated yet
    run(site, 'KN-02')
    code, sent = post(site, '/mei/cases/KN-02/handoff', to='Bộ phận hoàn tiền', note='Xem giúp')
    assert code == 200 and sent['run'] == 1 and sent['sent_outside'] is False
    text = site('GET', f'{BASE}/mei/cases/KN-02/dossier')[1]['text']
    for part in ('KN-02', '500.000', 'mei_ledger:KN-02/LEDGER-2', 'Bộ phận hoàn tiền', 'mô phỏng'):
        assert part in text, part
    run(site, 'KN-05')
    assert 'Đề nghị cung cấp' in site('GET', f'{BASE}/mei/cases/KN-05/dossier')[1]['text']


def verify(site, case, verdict, who=None):
    seen = site('GET', BASE + '/mei')[1]
    verify.n += 1
    return site('POST', f'{BASE}/mei/cases/{case}/verify', dict(release_id=seen['release_id'], expected_version=seen['version'], request_id=f'verify-{verify.n:06d}',
                verdict=verdict, basis='BANK_LETTER', reference='CV-01/2026'), **({'who': who} if who else {}))


verify.n = 0


def test_ai_person_and_verified_answer_are_scored_apart(site):
    assert site('GET', BASE + '/mei')[1]['scores']['cases'] == 0
    run(site, 'KN-02')
    post(site, '/mei/cases/KN-02/feedback', verdict='TWO_OBLIGATIONS')
    same_person = verify(site, 'KN-02', 'DOUBLE_CHARGE')[1]
    assert same_person['independent'] is False and site('GET', BASE + '/mei')[1]['scores']['cases'] == 0
    run(site, 'KN-03')
    assert verify(site, 'KN-03', 'DOUBLE_CHARGE')[1]['independent'] is True
    s = site('GET', BASE + '/mei')[1]['scores']
    assert (s['cases'], s['ai_first_right'], s['ai_last_right'], s['refuted']) == (1, 0, 0, 1) and s['cost_per_correct'] is None
    assert file_of(site, 'KN-03')['runs'][0]['refuted'] is True                          # verified evidence overrules the answer


def test_an_answer_against_the_verified_outcome_is_marked_at_once(site):
    run(site, 'KN-03')
    verify(site, 'KN-03', 'DOUBLE_CHARGE')
    assert run(site, 'KN-03')['refuted'] is True


def test_only_independently_verified_cases_teach_and_old_runs_keep_their_memory(site):
    run(site, 'KN-02')
    before = site('GET', BASE + '/mei')[1]['learned_from']
    run(site, 'KN-03')
    verify(site, 'KN-03', 'TWO_OBLIGATIONS')
    assert site('GET', BASE + '/mei')[1]['learned_from'] == before + 1
    assert run(site, 'KN-02')['options']['learned'] == ['KN-03-0001']
    assert file_of(site, 'KN-02', '?replay=1')['replay']['same'] and file_of(site, 'KN-02', '?replay=2')['replay']['same']
    assert verify(site, 'KN-03', None)[0] == 200                                         # withdrawn: it no longer teaches
    assert site('GET', BASE + '/mei')[1]['learned_from'] == before


def test_cases_of_one_merchant_are_invisible_to_another(site):
    case = new(site)
    assert site('GET', f'/api/merchants/MCH-952/assurance/mei/cases/{case}')[0] in (403, 404)


def test_a_notice_that_names_an_entry_nobody_has_is_provisional_and_asked_about(site):
    out = run(site, 'KN-09')
    assert out['result']['verdict'] == 'NOTICE_REPEATED' and out['result']['provisional'] == 'reference'      # ledger and bank agree, the customer is asked
    assert [q['kind'] for q in out['questions']] == ['REFERENCE']


def test_the_templates_can_be_read_back(site):
    from backend.data_integration.complaint_sources import COLUMNS, template
    assert set(COLUMNS) == {'LEDGER', 'BANK', 'REVERSALS', 'ALLOCATION', 'INVOICES'} and template('INVOICES').startswith('Mã giao dịch,')
    assert (ROOT / 'datasets/vnpt/bien-nhan-KN-05.png').is_file()


def test_the_whole_story_ai_and_person_wrong_then_verified_by_someone_else(site):
    from test_vnpt_mei_api import teach
    lesson = teach(site, 'KN-07', 'ALLOCATION')
    for step in ('shadow', 'activate'):
        assert post(site, f'/mei/lessons/{lesson}/{step}')[0] == 200
    assert run(site, 'KN-08')['result']['verdict'] == 'TWO_OBLIGATIONS'
    post(site, '/mei/cases/KN-08/feedback', verdict='TWO_OBLIGATIONS')
    out = verify(site, 'KN-08', 'DOUBLE_CHARGE', who='ACC-MAI')
    assert out[0] == 200 and out[1]['independent'] and out[1]['refutes'] == 1 and out[1]['suspended'] == [lesson]
    assert run(site, 'KN-08', later=True)['refuted'] is False
    s = site('GET', BASE + '/mei')[1]['scores']
    assert (s['both_wrong'], s['person_right'], s['ai_first_right'], s['ai_last_right']) == (1, 0, 0, 1) and s['cost_per_correct'] > 0
