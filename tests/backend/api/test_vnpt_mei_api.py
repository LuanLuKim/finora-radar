"""The complaint journey on the running API: same notices, different evidence, late records, lessons and replay."""
from tests_vnpt_site import BASE, site  # noqa: F401

COUNT = iter(range(10**6))


def post(site, path, **body):
    seen = site('GET', BASE + '/mei')[1]
    return site('POST', BASE + path, dict(release_id=seen['release_id'], expected_version=seen['version'],
                                          request_id=f'request-{next(COUNT):06d}', **body))


def run(site, case, **body):
    status, out = post(site, f'/mei/cases/{case}/run', **body)
    assert status == 200, out
    return out


def test_the_same_complaint_has_different_answers(site):
    cases = site('GET', BASE + '/mei')[1]['cases']
    assert len({(c['title'], c['amount_vnd'], c['gap_seconds']) for c in cases if c['case_id'] < 'KN-17'}) == 1
    want = {'KN-01': 'NOTICE_REPEATED', 'KN-02': 'DOUBLE_CHARGE', 'KN-03': 'TWO_OBLIGATIONS', 'KN-04': 'REVERSED', 'KN-05': None, 'KN-06': 'TWO_OBLIGATIONS'}
    got = {case: run(site, case) for case in want}
    assert {c: r['result']['verdict'] for c, r in got.items()} == want
    assert got['KN-02']['result']['review_refund_vnd'] == 500_000 and got['KN-02']['stop_reason'] == 'ENOUGH_EVIDENCE'
    assert got['KN-05']['result']['missing'][0]['provider'] and got['KN-05']['stop_reason'] == 'NO_SOURCE_LEFT'
    assert all(s['records'] for s in got['KN-03']['steps'] if s['row_ids'])


def test_one_step_at_a_time_ends_like_the_full_run(site):
    first = run(site, 'KN-03', steps=1)
    assert len(first['steps']) == 1 and first['stop_reason'] == 'WAITING' and first['next']
    last = run(site, 'KN-03', steps=4)
    assert last['result']['verdict'] == 'TWO_OBLIGATIONS'


def test_a_late_table_closes_the_open_case_and_keeps_the_history(site):
    assert run(site, 'KN-05')['result']['verdict'] is None
    assert run(site, 'KN-05', later=True)['result']['verdict'] == 'DOUBLE_CHARGE'
    history = site('GET', BASE + '/mei/cases/KN-05')[1]['runs']
    assert [r['result']['verdict'] for r in history] == [None, 'DOUBLE_CHARGE'] and not history[0]['refuted']


def teach(site, case, first):
    status, note = post(site, f'/mei/cases/{case}/feedback', verdict='TWO_OBLIGATIONS', first_source=first, note='đọc nguồn này trước')
    assert status == 200 and note['verified'] is False
    return note['lesson_id']


def lesson_of(site, lesson):
    return next(x for x in site('GET', BASE + '/mei')[1]['lessons'] if x['lesson_id'] == lesson)


def test_a_lesson_is_tried_used_and_suspended_when_late_evidence_refutes_it(site):
    lesson = teach(site, 'KN-07', 'ALLOCATION')
    assert post(site, f'/mei/lessons/{lesson}/activate')[0] == 409                      # not tried yet
    tried = post(site, f'/mei/lessons/{lesson}/shadow')[1]
    assert tried['status'] == 'PASSED' and tried['trial']['cases'] >= 10 and not tried['trial']['harmed']
    assert post(site, f'/mei/lessons/{lesson}/activate')[1]['status'] == 'ACTIVE'
    wrong = run(site, 'KN-08')                                                           # the table is wrong, so the lesson and the person are too
    assert wrong['result']['verdict'] == 'TWO_OBLIGATIONS' and any(s['lesson_id'] == lesson for s in wrong['steps'])
    fixed = run(site, 'KN-08', later=True)
    assert fixed['result']['verdict'] == 'DOUBLE_CHARGE' and fixed['refutes'] == 1 and fixed['suspended'] == [lesson]
    assert lesson_of(site, lesson)['status'] == 'SUSPENDED'
    assert site('GET', BASE + '/mei/cases/KN-08')[1]['runs'][0]['refuted'] is True
    assert site('GET', BASE + '/mei/cases/KN-08?replay=1')[1]['replay']['same'] is True  # the old run is still reproducible


def test_a_lesson_without_a_clear_gain_fails(site):
    lesson = teach(site, 'KN-06', 'LEDGER')
    assert post(site, f'/mei/lessons/{lesson}/shadow')[1]['status'] == 'FAILED'
    assert post(site, f'/mei/lessons/{lesson}/activate')[0] == 409


def test_a_second_source_finds_the_wrong_table(site):
    out = run(site, 'KN-08', cross_check=True)
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' or out['stop_reason'] == 'CONFLICT'


def test_an_old_run_can_be_reproduced(site):
    run(site, 'KN-05')
    run(site, 'KN-05', later=True)
    body = site('GET', BASE + '/mei/cases/KN-05?replay=1')[1]
    assert body['replay'] == dict(run=1, same=True)


def test_nothing_financial_changes_and_bad_input_is_refused(site):
    before = site('GET', BASE + '/overview')[1]['cashflow']
    run(site, 'KN-02')
    assert site('GET', BASE + '/overview')[1]['cashflow'] == before
    assert site('GET', BASE + '/mei/cases/NOPE')[0] == 404 and site('GET', BASE + '/mei', who=None)[0] in (401, 403)
    assert post(site, '/mei/cases/KN-02/run', steps='x')[0] == 400
    assert post(site, '/mei/cases/KN-02/feedback', verdict='NOPE')[0] == 400
    assert site('GET', '/api/merchants/MCH-952/assurance/mei')[1].get('cases', []) == []


def test_the_answer_key_is_not_in_the_demo_file():
    from tests_vnpt import ROOT
    text = (ROOT / 'datasets/vnpt/mei-demo.json').read_text(encoding='utf-8')
    assert not any(word in text for word in ('truth', 'verified', 'DOUBLE_CHARGE', 'NOTICE_REPEATED'))


def test_older_or_weaker_evidence_never_overrules_a_stronger_answer(site):
    assert run(site, 'KN-08', later=True)['result']['verdict'] == 'DOUBLE_CHARGE'
    again = run(site, 'KN-08')
    assert again['result']['verdict'] == 'DOUBLE_CHARGE' and again['refutes'] is None
    run(site, 'KN-02', cross_check=True)
    history = site('GET', BASE + '/mei/cases/KN-02')[1]['runs']
    run(site, 'KN-02')
    after = site('GET', BASE + '/mei/cases/KN-02')[1]['runs']
    assert after[-1]['steps'] == history[-1]['steps'] and not any(r['refuted'] for r in after)
