"""The deadline and the clause behind it, on the running API."""
from urllib.parse import quote

from test_vnpt_mei_api import post, run, site  # noqa: F401
from tests_vnpt_site import BASE


def policy(site, case='KN-01'):
    return site('GET', f'{BASE}/mei/cases/{case}')[1]['policy']


def ask(site, query, case='KN-01'):
    return site('GET', f'{BASE}/mei/cases/{case}/policy?q={quote(query)}')


def test_a_case_shows_its_deadline_and_the_words_of_the_clause(site):
    seen = policy(site)
    assert seen['clock']['due'] == '2027-01-04' and seen['clock']['days_left'] == 22 and seen['clock']['today'] == '2026-12-02'
    assert seen['quote'] in seen['clause']['text'] and seen['clause']['where'] == 'Điều 6 khoản 3 điểm c' and seen['reviewed'] is False
    listed = site('GET', BASE + '/mei')[1]['cases'][0]['clock']
    assert listed == dict(status='ON_TIME', due='2027-01-04', days_left=22)


def test_search_stays_inside_the_partner_of_the_case(site):
    status, found = ask(site, 'bảng phân bổ kỳ mới gửi khi nào')
    assert status == 200 and found['passages'][0]['passage_id'] == 'P01-TB2-1'
    assert not {p['passage_id'] for p in found['passages']} & {'P01-TB1-1', 'P02-TB1-1', 'P03-TB1-1'}
    assert ask(site, 'zzz')[1]['passages'] == [] and ask(site, '')[0] == 400 and ask(site, 'hạn', 'KN-99')[0] == 404


def test_the_deadline_never_changes_the_answer_and_is_in_the_dossier(site):
    before = run(site, 'KN-02')
    policy(site, 'KN-02')
    assert run(site, 'KN-02')['result'] == before['result']
    assert 'hạn xử lý 2027-01-04' in site('GET', f'{BASE}/mei/cases/KN-02/dossier')[1]['text']


def test_an_independent_verification_stops_the_clock(site):
    run(site, 'KN-02')
    assert post(site, '/mei/cases/KN-02/verify', verdict='DOUBLE_CHARGE', basis='BANK_LETTER', reference='CV-01')[0] == 200
    assert policy(site, 'KN-02')['clock']['status'] == 'CLOSED_IN_TIME'
