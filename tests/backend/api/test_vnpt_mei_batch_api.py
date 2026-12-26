"""Several complaints at once: a table is opened once for all of them, and a case that waits for a table runs again when it arrives."""
import pytest
from test_vnpt_mei_api import post, run
from test_vnpt_mei_cases_api import BILLS, LEDGER, SYNC, attach, file_of, new
from tests_vnpt_site import BASE, site  # noqa: F401


def batch(site, **body):
    status, out = post(site, '/mei/batch', **body)
    assert status == 200, out
    return out


def listed(site, case):
    return next(c for c in site('GET', BASE + '/mei')[1]['cases'] if c['case_id'] == case)


def test_a_table_is_paid_for_once_and_the_answers_do_not_change(site):
    cases = ['KN-01', 'KN-02', 'KN-03', 'KN-04']                            # one partner, one month
    out = batch(site, cases=cases)
    runs = {c: file_of(site, c)['runs'][-1] for c in cases}
    assert {c: r['result']['verdict'] for c, r in runs.items()} == {'KN-01': 'NOTICE_REPEATED', 'KN-02': 'DOUBLE_CHARGE', 'KN-03': 'TWO_OBLIGATIONS', 'KN-04': 'REVERSED'}
    paid = [s['source'] for r in runs.values() for s in r['steps'] if s['cost']]
    assert len(paid) == len(set(paid)) and out['cost'] == sum(r['cost'] for r in runs.values()) and out['saved'] > 0
    shared = next(s for s in runs['KN-02']['steps'] if s['source'] == 'LEDGER')
    assert shared['shared_from'] == 'KN-01' and shared['cost'] == shared['minutes'] == 0 and shared['records']
    assert all(file_of(site, c, '?replay=1')['replay']['same'] for c in cases)


def test_the_batch_reads_the_same_sources_as_single_runs(site):
    batch(site, cases=['KN-02', 'KN-03'])
    together = {c: file_of(site, c)['runs'][0] for c in ('KN-02', 'KN-03')}
    for case, first in together.items():
        alone = run(site, case)
        assert [(s['source'], s['status'], s['row_ids']) for s in alone['steps']] == [(s['source'], s['status'], s['row_ids']) for s in first['steps']]
        assert alone['result'] == first['result'] and all('shared_from' not in s for s in alone['steps'])


def test_other_partners_and_other_versions_of_a_table_are_not_shared(site):
    batch(site, cases=['KN-02', 'KN-07'])                                   # P01 and P03
    assert all('shared_from' not in s for s in file_of(site, 'KN-07')['runs'][0]['steps'])
    a, b = new(site, channel='VI'), new(site, channel='QR')
    for case, synced in ((a, SYNC), (b, dict(synced_to='2026-12-30T00:00:00+07:00'))):
        assert attach(site, case, 'LEDGER', LEDGER.format('Thất bại'), **synced)[0] == 200
    batch(site, cases=[a, b])
    assert 'shared_from' not in file_of(site, b)['runs'][0]['steps'][0]
    c = new(site, channel='ATM')
    assert attach(site, c, 'LEDGER', LEDGER.format('Thất bại'), **SYNC)[0] == 200                 # the very same file as a
    batch(site, cases=[a, c])
    assert file_of(site, c)['runs'][0]['steps'][0]['shared_from'] == a


def test_an_open_case_waits_for_its_table_and_runs_again_when_it_arrives(site):
    case = new(site)
    for source, text in (('LEDGER', LEDGER.format('Hoàn tất')), ('REVERSALS', 'Mã giao dịch,Số tiền\n')):
        assert attach(site, case, source, text, **SYNC)[0] == 200
    assert run(site, case)['stop_reason'] == 'NO_SOURCE_LEFT'
    row = listed(site, case)
    assert row['waits_for'] == ['ALLOCATION', 'INVOICES'] and row['next_step'] == 'WAIT' and row['recheck'] == []
    assert batch(site)['cases'] == []                                         # nothing arrived, so nothing runs
    assert attach(site, case, 'ALLOCATION', BILLS.format('HD1'), period='2026-12')[0] == 200
    assert listed(site, case)['recheck'] == ['ALLOCATION']
    out = batch(site)
    assert [(c['case_id'], c['verdict']) for c in out['cases']] == [(case, 'DOUBLE_CHARGE')]
    row = listed(site, case)
    assert row['waits_for'] == row['recheck'] == [] and row['next_step'] is None and batch(site)['cases'] == []


def test_a_file_that_does_not_help_does_not_loop(site):
    case = new(site)
    assert run(site, case)['result']['verdict'] is None
    assert attach(site, case, 'LEDGER', LEDGER.format('Hoàn tất'), synced_to='2026-12-10T08:00:01+07:00')[0] == 200     # still behind
    assert listed(site, case)['recheck'] == [] and batch(site)['cases'] == []


def test_a_clash_goes_to_a_person_and_never_waits(site):
    assert run(site, 'KN-17')['stop_reason'] == 'CONFLICT'
    row = listed(site, 'KN-17')
    assert row['next_step'] == 'PERSON' and row['waits_for'] == [] and row['recheck'] == []


def test_the_demo_can_show_late_tables_arriving_for_every_waiting_case(site):
    waiting = ['KN-05', 'KN-10', 'KN-11']
    batch(site, cases=waiting)
    assert all(listed(site, c)['next_step'] == 'WAIT' for c in waiting)
    out = batch(site, later=True)
    assert [c['case_id'] for c in out['cases']] == waiting and all(c['verdict'] for c in out['cases'])
    assert file_of(site, 'KN-05')['runs'][-1]['result']['verdict'] == 'DOUBLE_CHARGE'


@pytest.mark.parametrize('body, status', [(dict(cases=['NOPE']), 404), (dict(cases=['KN-01', 'KN-01']), 400), (dict(cases=[]), 400), (dict(cases='KN-01'), 400), (dict(later='x'), 400), (dict(steps=1), 400)])
def test_bad_batches_are_refused_whole(site, body, status):
    assert post(site, '/mei/batch', **body)[0] == status
    assert file_of(site, 'KN-01')['runs'] == []


def test_a_repeated_request_changes_nothing(site):
    seen = site('GET', BASE + '/mei')[1]
    body = dict(release_id=seen['release_id'], expected_version=seen['version'], request_id='batch-once-1', cases=['KN-01', 'KN-02'])
    first, again = site('POST', BASE + '/mei/batch', body), site('POST', BASE + '/mei/batch', body)
    assert first[0] == again[0] == 200 and again[1]['repeated'] and len(file_of(site, 'KN-01')['runs']) == 1
