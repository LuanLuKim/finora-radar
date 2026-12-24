"""E6 and the whole demo path. The published release must never move."""
import json

from tests_vnpt_site import BASE, CONFIRMED, MID, head, site        # noqa: F401 - site is a fixture

NAMES = ('expected_net_vnd', 'verified_received_vnd', 'pending_vnd', 'outstanding_vnd', 'unverified_vnd')


def test_demo_path_keeps_the_release_and_the_money(site):                   # noqa: F811
    db = site.api.db
    before = json.dumps(db.get_release(site.api.binding(MID)[1].release_id), sort_keys=True, default=str)
    overview = site('GET', BASE + '/overview')[1]
    draft = site('POST', BASE + '/read-notice', head(site, 'request-1', sample_id='notice-qr-prefix'))[1]
    ask = lambda request, candidate: site('POST', BASE + '/preview', head(
        site, request, draft_id=draft['draft_id'], confirmed=CONFIRMED, candidate=candidate))[1]
    wide = ask('request-2', dict(prefix='QR-', partner_id='P01', rail=None, effective_from='2026-10-01'))
    assert wide['verdict'] == 'BLOCKED' and wide['history']['passes_history'] and wide['counterexample']['input_rows']
    good = ask('request-3', None)
    assert good['verdict'] == 'REVIEW_REQUIRED' and good['changed_without_finding'] and good['work']['full_scan_equal']
    assert set(good['changed_ids']) < {o.order_id for o in site.api.binding(MID)[1].orders}
    assert good['residual']['receivable_vnd'] == 10_000 + 6_000_000 + 3_990_000
    saved = site('GET', f"{BASE}/runs/{wide['run_id']}")[1]
    assert saved['is_current'] and saved['report']['verdict'] == 'BLOCKED'
    after = json.dumps(db.get_release(site.api.binding(MID)[1].release_id), sort_keys=True, default=str)
    assert before == after and site('GET', BASE + '/overview')[1]['cashflow'] == overview['cashflow']


def test_e6_new_credit_suggests_a_review_and_keeps_the_original(site):      # noqa: F811
    incident = next(i for i in site('GET', BASE + '/overview')[1]['incidents'] if i['bucket'] == 'unverified')
    assert incident['amount_vnd'] == 6_000_000
    made = site('POST', BASE + '/cases', head(site, 'request-1', incident_id=incident['incident_id']))[1]
    preview = site('GET', f"{BASE}/cases/{made['case_id']}")[1]['review_preview']
    assert [preview['simulated'][n] for n in NAMES] == [492_000_000, 476_000_000, 12_000_000, 4_000_000, 0]
    assert [preview['original'][n] for n in NAMES] == [492_000_000, 470_000_000, 12_000_000, 4_000_000, 6_000_000]
    assert preview['simulation'] and preview['suggested_status'] == 'REVIEW_REQUIRED'
    assert site('GET', f"{BASE}/cases/{made['case_id']}")[1]['status'] == 'WAITING_EVIDENCE'
    assert site('GET', BASE + '/overview')[1]['cashflow']['verified_received_vnd'] == 470_000_000


def test_old_runs_stay_readable_and_marked_when_the_release_changes(site):  # noqa: F811
    draft = site('POST', BASE + '/read-notice', head(site, 'request-1', sample_id='notice-qr-prefix'))[1]
    done = site('POST', BASE + '/preview', head(site, 'request-2', draft_id=draft['draft_id'], confirmed=CONFIRMED))[1]
    old = head(site, 'request-3', draft_id=draft['draft_id'], confirmed=CONFIRMED)
    from datetime import timedelta
    site.api.as_of -= timedelta(hours=1)
    site.api.refresh()
    assert site.api.binding(MID)[1].release_id != old['release_id']
    assert site('GET', f"{BASE}/runs/{done['run_id']}")[1]['is_current'] is False
    assert site('POST', BASE + '/preview', old)[0] == 409
