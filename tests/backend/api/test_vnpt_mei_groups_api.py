"""Several complaints with one cause: read a dead source fewer times, ask once, and turn a repeated misreading into a tested rule."""
import pytest
from test_vnpt_mei_api import post, run, site  # noqa: F401
from tests_vnpt_site import BASE

from backend.orchestrator.mei_rules import read_reference, rewrite

LATE, RENAMED = ('KN-10', 'KN-11', 'KN-12', 'KN-13'), ('KN-14', 'KN-15', 'KN-16')
RULE = dict(partner_id='P05', channel='VI', prefix='VQ-', effective_from='2026-11-01', reference='CV-05/2026', scope='exact')


def overview(site):
    return site('GET', BASE + '/mei')[1]


def as_khoa(site, path):
    seen = overview(site)
    return site('POST', BASE + path, dict(release_id=seen['release_id'], expected_version=seen['version'], request_id='khoa-' + path[-20:].replace('/', '-')), who='ACC-MAI')


def test_nobody_pays_for_a_dead_source_and_the_third_case_says_who_else_met_it(site):
    runs = {c: run(site, c) for c in LATE}
    assert all({s['source'] for s in runs[c]['skipped']} == {'LEDGER', 'ALLOCATION', 'INVOICES'} for c in LATE)      # their own sync time says so
    assert runs['KN-10']['skipped'][0]['from_cases'] == []
    skipped = {s['source']: s['from_cases'] for s in runs['KN-12']['skipped']}
    assert skipped['LEDGER'] == ['KN-10', 'KN-11'] and 'LEDGER' not in {s['source'] for s in runs['KN-12']['steps']}
    assert runs['KN-12']['cost'] == runs['KN-10']['cost'] == 5 and runs['KN-12']['result']['verdict'] is runs['KN-10']['result']['verdict'] is None
    assert {m['source']: m['status'] for m in runs['KN-12']['result']['missing']} == {m['source']: m['status'] for m in runs['KN-10']['result']['missing']}
    assert site('GET', BASE + '/mei/cases/KN-12?replay=1')[1]['replay']['same'] is True


def test_a_person_can_ask_to_read_everything_again_and_new_data_is_always_read(site):
    for c in LATE[:2]:
        run(site, c)
    assert run(site, 'KN-12', reread=True)['skipped'] == []
    assert run(site, 'KN-13')['skipped']
    later = run(site, 'KN-13', later=True)
    assert 'ALLOCATION' not in {s['source'] for s in later['skipped']} and later['result']['verdict'] == 'TWO_OBLIGATIONS'


def test_a_group_asks_once_without_naming_a_customer(site):
    for c in LATE:
        run(site, c)
    group = next(g for g in overview(site)['groups'] if g['source'] == 'ALLOCATION')
    assert group['open'] == list(LATE) and group['partner_id'] == 'P04'
    status, out = site('GET', BASE + '/mei/groups/request?partner=P04&period=2026-11&source=ALLOCATION')
    assert status == 200 and all(c in out['text'] for c in LATE) and 'ACC-' not in out['text'] and 'chưa gửi' in out['text']
    assert site('GET', BASE + '/mei/groups/request?partner=P01&period=2026-11&source=ALLOCATION')[0] == 404


def test_cases_of_other_partners_do_not_form_a_group(site):
    for c in ('KN-05', 'KN-06'):
        run(site, c)
    assert overview(site)['groups'] == []


def test_a_repeated_misreading_becomes_a_rule_only_after_an_attack_a_trial_and_a_second_person(site):
    assert overview(site)['patterns'] == [] and post(site, '/mei/rules', **RULE)[0] == 400
    assert all(run(site, c)['result']['provisional'] == 'reference' for c in RENAMED)
    [found] = overview(site)['patterns']
    assert found['prefix'] == 'VQ-' and found['cases'] == list(RENAMED)
    status, rule = post(site, '/mei/rules', **RULE)
    assert status == 200 and rule['status'] == 'PASSED', rule
    assert rule['trial'] == dict(cases=3, resolved=3, harmed=0, still_open=0) and rule['attack']['cases'] == 100
    path = f"/mei/rules/{rule['rule_id']}/activate"
    assert post(site, path)[0] == 400                                                     # the author cannot approve it
    assert run(site, 'KN-14')['result']['provisional'] == 'reference'                     # and it is not in use yet
    status, active = as_khoa(site, path)
    assert status == 200 and active['status'] == 'ACTIVE' and active['approved_by'] == 'ACC-MAI'
    after = {c: run(site, c) for c in RENAMED}
    assert [r['result']['verdict'] for r in after.values()] == ['NOTICE_REPEATED', 'DOUBLE_CHARGE', 'TWO_OBLIGATIONS']
    assert after['KN-15']['rewritten'][0]['to'] == 'TX-KN-15-1' and overview(site)['patterns'] == []
    seen = site('GET', BASE + '/mei/cases/KN-14?replay=1')[1]
    assert seen['replay']['same'] is True and seen['complaint']['notices'][0][2] == 'VQ-TX-KN-14-1'   # what the customer sent is kept
    assert post(site, f"/mei/rules/{rule['rule_id']}/suspend")[1]['status'] == 'SUSPENDED'
    assert run(site, 'KN-14')['result']['provisional'] == 'reference'


@pytest.mark.parametrize('scope', ['any_partner', 'any_time'])
def test_a_rule_wider_than_what_was_confirmed_is_blocked_with_an_example(site, scope):
    for c in RENAMED:
        run(site, c)
    rule = post(site, '/mei/rules', **{**RULE, 'scope': scope})[1]
    assert rule['status'] == 'BLOCKED' and rule['attack']['violation']['code'] == 'OUTSIDE_SCOPE_CHANGED' and rule['attack']['input_rows']
    assert as_khoa(site, f"/mei/rules/{rule['rule_id']}/activate")[0] == 409


def test_bad_rules_are_refused(site):
    for c in RENAMED:
        run(site, c)
    for change in (dict(prefix='XX-'), dict(partner_id='P01'), dict(effective_from='x'), dict(reference=''), dict(scope='all')):
        assert post(site, '/mei/rules', **{**RULE, **change})[0] == 400, change


def test_a_reference_is_read_only_inside_the_confirmed_scope():
    read = lambda ref='VQ-1', partner='P05', channel='VI', day='2026-11-01': read_reference(RULE, ref, partner, channel, day)
    assert read() == '1' and read('VQ-VQ-1') == 'VQ-1'
    assert read(partner='P01') == read(channel='CARD') == read(day='2026-10-31') == 'VQ-1' and read('VQ-') == 'VQ-'
    asked, changed = rewrite(dict(partner_id='P05', notices=[['N', '2026-11-18T10:00:00+07:00', None]]), [dict(RULE, rule_id='R')])
    assert asked['notices'][0][2] is None and changed == []
