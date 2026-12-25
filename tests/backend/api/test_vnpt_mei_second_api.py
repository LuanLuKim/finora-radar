"""Direction C on the running API: two sources in time, words confirmed by a person, reminders, learning and replay."""
from test_vnpt_mei_api import post, run
from test_vnpt_mei_cases_api import BILLS, SYNC, attach, file_of, full, verify
from tests_vnpt_site import BASE, site  # noqa: F401

from backend.orchestrator import mei as service


def listed(site, case):
    return next(c for c in site('GET', BASE + '/mei')[1]['cases'] if c['case_id'] == case)


def tell(site, case, text, says):
    status, draft = post(site, f'/mei/cases/{case}/statements', text=text)
    assert status == 200, draft
    status, out = post(site, f"/mei/cases/{case}/statements/{draft['statement_id']}/confirm", says=says)
    assert status == 200, out
    return draft


def test_a_large_case_with_a_wrong_table_is_held_instead_of_answered_wrongly(site):
    out = run(site, 'KN-17')
    assert out['stop_reason'] == 'CONFLICT' and out['result']['verdict'] is None and out['second']['reason'] == 'AMOUNT'


def test_a_large_case_with_one_table_is_provisional_until_the_second_arrives(site):
    out = run(site, 'KN-18')
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and out['result']['provisional'] == 'links' and listed(site, 'KN-18')['provisional'] == 'links'
    assert 'Kết luận tạm' in site('GET', BASE + '/mei/cases/KN-18/dossier')[1]['text']
    later = run(site, 'KN-18', later=True)
    assert later['result']['two_sources'] and later['result']['provisional'] is None and listed(site, 'KN-18')['recheck'] == []


def test_the_list_says_when_a_missing_source_has_arrived(site):
    case = full(site)
    assert run(site, case)['result']['provisional'] == 'links' and listed(site, case)['recheck'] == []
    bills = 'Mã giao dịch,Mã hóa đơn,Mã nghĩa vụ\nA1,HD1,NV1\nA2,HD1,NV1\n'
    code, out = attach(site, case, 'INVOICES', bills, **SYNC)
    assert code == 200, out
    assert listed(site, case)['recheck'] == ['INVOICES']
    assert run(site, case, cross_check=True)['result']['two_sources'] and listed(site, case)['recheck'] == []


def test_confirmed_words_raise_a_question_and_unconfirmed_words_do_not(site):
    assert run(site, 'KN-19')['result']['verdict'] == 'TWO_OBLIGATIONS'                    # the table is wrong and nothing says so
    text = file_of(site, 'KN-19')['sample_words']
    draft = post(site, '/mei/cases/KN-19/statements', text=text)[1]
    assert draft['says'] is None and draft['reason'] == 'MODEL_OFF'                         # without the model a person still can
    assert run(site, 'KN-19')['result']['verdict'] == 'TWO_OBLIGATIONS'
    assert post(site, f"/mei/cases/KN-19/statements/{draft['statement_id']}/confirm", says='ONE')[0] == 200
    out = run(site, 'KN-19')
    assert out['second']['reason'] == 'DOUBT' and out['second']['says'] == 'ONE' and out['result']['provisional'] == 'links'
    assert [(q['kind'], q['to']) for q in out['questions']] == [('WORDS', 'Khách hàng')]
    assert 'cần hỏi lại' in site('GET', BASE + '/mei/cases/KN-19/dossier')[1]['text']
    later = run(site, 'KN-19', later=True)
    assert later['result']['verdict'] == 'DOUBLE_CHARGE' and later['questions'] == [] and later['refutes'] == 3
    assert all(file_of(site, 'KN-19', f'?replay={n}')['replay']['same'] for n in (1, 2, 3, 4))


def test_words_alone_do_not_change_a_right_answer(site):
    tell(site, 'KN-03', 'Tôi chỉ mua một đơn thôi.', 'ONE')
    assert run(site, 'KN-03')['result']['verdict'] == 'TWO_OBLIGATIONS'


def test_bad_words_are_refused(site):
    assert post(site, '/mei/cases/KN-01/statements', text='abc')[0] == 400 and post(site, '/mei/cases/NOPE/statements', text='Tôi mua một đơn')[0] == 404
    draft = post(site, '/mei/cases/KN-01/statements', text='Tôi mua một đơn')[1]
    assert post(site, f"/mei/cases/KN-01/statements/{draft['statement_id']}/confirm", says='BA')[0] == 400
    assert post(site, '/mei/cases/KN-01/statements/LK-x/confirm', says='ONE')[0] == 404


def test_a_verified_case_teaches_how_often_a_table_slips(site):
    slips = lambda: {(x['partner_id'], x['source']): (x['wrong'], x['cases']) for x in site('GET', BASE + '/mei')[1]['experience']}
    before = slips()['P01', 'ALLOCATION']
    run(site, 'KN-17')
    assert verify(site, 'KN-17', 'DOUBLE_CHARGE')[0] == 200
    assert slips()['P01', 'ALLOCATION'] == (before[0] + 1, before[1] + 1)


def test_a_run_stored_before_this_change_is_rebuilt_without_the_new_rules(site):
    run(site, 'KN-17')
    stored = file_of(site, 'KN-17')['runs'][0]['options']
    old = {k: v for k, v in stored.items() if k not in ('second_from', 'doubt_from', 'says')} | dict(known=[])
    assert {'second_from', 'doubt_from', 'says'} <= set(stored)
    case = next(c for c in service.files.load('mei-demo.json') if c['complaint']['case_id'] == 'KN-17')

    class Empty:
        def list(self, *a): return []
        def get(self, *a): return None
    assert service._investigate(Empty(), 'MCH-951', case, (), old)['result']['verdict'] == 'TWO_OBLIGATIONS'
