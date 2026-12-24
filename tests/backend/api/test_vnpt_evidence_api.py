"""H5, H6 and H7 on the running API with the demo merchant."""
from tests_vnpt_site import BASE, site  # noqa: F401


def claims(site, incident):
    return site('GET', f"{BASE}/incidents/{incident['incident_id']}/evidence")


def incident(site, bucket):
    return next(i for i in site('GET', BASE + '/overview')[1]['incidents'] if i['bucket'] == bucket)


def test_the_unverified_batch_is_supported_by_the_partner_only(site):
    status, body = claims(site, incident(site, 'unverified'))
    assert status == 200 and body['mode'] == 'READ_ONLY'
    first = body['orders'][0]
    assert first['claims']['PSP_RECORDED']['status'] == 'VERIFIED'
    assert first['claims']['MERCHANT_RECEIVED']['status'] == 'SUPPORTED'
    assert first['claims']['READY_TO_RESOLVE']['status'] == 'INSUFFICIENT'
    assert any(n['kind'] == 'settlements' for n in first['why']['nodes']) and first['why']['complete']


def test_the_overview_counts_orders_that_are_ready(site):
    ready = site('GET', BASE + '/evidence')[1]
    assert ready['orders'] == sum(ready['ready'].values()) and 0 < ready['ready']['VERIFIED'] < ready['orders']


def test_withdrawing_a_bank_credit_names_the_conclusions_it_moves(site):
    body = site('GET', BASE + '/evidence')[1]
    status, out = site('GET', f"{BASE}/evidence/withdraw?row={body['sample_credit_id']}")
    assert status == 200 and out['changed'] and out['equals_full_scan'] and out['rows_read'] < out['full_rows_read']
    assert out['mode'] == 'SIMULATION' and site('GET', BASE + '/evidence')[1] == body
    assert site('GET', BASE + '/evidence/withdraw?row=bank_statement:NOPE')[0] == 404


def test_a_fee_scenario_changes_only_the_simulation(site):
    before = site('GET', BASE + '/overview')[1]
    status, out = site('GET', BASE + '/scenario?partner=P01&rail=CARD&from=2026-11-01&bps=240')
    assert status == 200 and out['mode'] == 'SIMULATION' and out['delta']['fee_vnd'] > 0
    assert out['delta']['net_vnd'] == -out['delta']['fee_vnd'] and out['base_release_id'] == before['release_id']
    assert site('GET', BASE + '/overview')[1] == before
    assert site('GET', BASE + '/scenario?partner=P01&rail=CARD&from=2026-11-01&days=3')[1]['delta']['net_vnd'] == 0


def test_the_baseline_fee_of_a_scenario_is_the_fee_of_the_report(site):
    flow = site('GET', BASE + '/overview')[1]['cashflow']
    out = site('GET', BASE + '/scenario?partner=P01&rail=CARD&from=2026-11-01&bps=220')[1]
    assert out['baseline']['fee_vnd'] == flow['valid_fee_vnd'] and out['baseline']['net_vnd'] == flow['expected_net_vnd']
    assert out['bank_recorded_vnd'] == flow['verified_received_vnd'] and set(out['delta'].values()) == {0}


def test_bad_scenarios_and_strangers_are_refused(site):
    for query in ('', 'partner=P01&rail=CARD&from=x&bps=1', 'partner=P01&rail=CARD&from=2026-11-01',
                  'partner=P01&rail=CARD&from=2026-11-01&bps=99999', 'partner=P9&rail=CARD&from=2026-11-01&bps=1'):
        assert site('GET', f'{BASE}/scenario?{query}')[0] == 400
    for path in ('/evidence', '/scenario?partner=P01&rail=CARD&from=2026-11-01&bps=1'):
        assert site('GET', BASE + path, who=None)[0] in (401, 403)
