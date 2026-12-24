"""The Radar endpoints over HTTP with a temporary store and the generated package."""
import json

from tests_vnpt_site import BASE, CONFIRMED, MID, head, open_api, site        # noqa: F401 - site is a fixture


def test_overview_reads_the_active_release(site):
    status, body = site('GET', BASE + '/overview')
    flow = body['cashflow']
    assert status == 200 and body['release_id'] == site.api.binding(MID)[1].release_id
    assert (flow['gross_order_vnd'], flow['verified_received_vnd'], flow['confirmed_loss_vnd']) == (500_000_000, 470_000_000, None)
    assert flow['gross_order_vnd'] - flow['verified_received_vnd'] == 30_000_000
    assert sum(flow[k] for k in ('pending_vnd', 'outstanding_vnd', 'unverified_vnd')) == 22_000_000
    assert 'separates' not in json.dumps(body) and 'reads_as' not in json.dumps(body)


def test_flag_off_leaves_no_endpoint(tmp_path, monkeypatch):
    from backend.api.routes import load_routes
    for flag in (None, '0'):
        api, web, db = open_api(tmp_path, monkeypatch, flag, f'off{flag}')
        assert not [p for _, p, _ in load_routes(api) if 'assurance' in p.pattern]
        web.shutdown(), web.server_close(), db.close()


def test_identity_and_merchant_scope(site):
    assert site('GET', BASE + '/overview', who=None)[0] in (200, 401)
    assert site('GET', BASE + '/overview', who='ACC-NOBODY')[0] == 401
    for path in ('/overview', '/cases/ASC-1', '/runs/RUN-1'):
        assert site('GET', f'/api/merchants/MCH-952/assurance{path}')[0] == 403


def test_unknown_items_and_bad_input(site):
    assert site('GET', BASE + '/runs/RUN-x')[0] == 404 and site('GET', BASE + '/cases/ASC-x')[0] == 404
    assert site('POST', BASE + '/read-notice', head(site, 'request-1', sample_id='../.env'))[0] == 404
    assert site('POST', BASE + '/cases', head(site, 'short', incident_id='x', role='owner'))[0] in (400, 404)
    assert site('POST', BASE + '/read-notice', head(site, 'x', sample_id='notice-qr-prefix'))[0] == 400


def test_retry_repeats_and_reuse_or_old_version_conflicts(site):
    first = head(site, 'request-1', sample_id='notice-qr-prefix')
    status, one = site('POST', BASE + '/read-notice', first)
    status2, two = site('POST', BASE + '/read-notice', first)
    assert (status, status2) == (200, 200) and one['draft_id'] == two['draft_id'] and two['repeated'] and one['ocr_mode'] == 'fixture'
    body = head(site, 'request-2', draft_id=one['draft_id'], confirmed=CONFIRMED)
    assert site('POST', BASE + '/preview', body)[0] == 200
    changed = dict(body, confirmed=dict(CONFIRMED, effective_from='2026-10-02'))
    assert site('POST', BASE + '/preview', changed)[0] == 409
    assert site('POST', BASE + '/preview', dict(body, request_id='request-3'))[0] == 409       # stale version
    assert site('POST', BASE + '/preview', dict(head(site, 'request-4', draft_id=one['draft_id'], confirmed=CONFIRMED), release_id='REL-old'))[0] == 409
    assert len(site('GET', BASE + '/overview')[1]['runs']) == 1


def test_a_case_needs_real_evidence_and_its_own_owner(site):
    incident = site('GET', BASE + '/overview')[1]['incidents'][0]['incident_id']
    assert site('POST', BASE + '/cases', head(site, 'request-1', incident_id=incident, evidence_ids=['EV-fake']))[0] == 400
    assert site('POST', BASE + '/cases', head(site, 'request-2', incident_id=incident, assignee_id='ACC-OTHER'))[0] == 403
    body = head(site, 'request-3', incident_id=incident)
    status, made = site('POST', BASE + '/cases', body)
    assert status == 200 and made['status'] == 'WAITING_EVIDENCE' and made['missing_queries']
    assert site('POST', BASE + '/cases', body)[1]['repeated']
    assert site('POST', BASE + '/cases', head(site, 'request-4', incident_id=incident))[0] == 409
    status, saved = site('GET', f"{BASE}/cases/{made['case_id']}")
    assert status == 200 and saved['is_current'] and saved['history']


def test_the_plan_shows_content_only_after_opening(site):
    incident = site('GET', BASE + '/overview')[1]['incidents'][0]['incident_id']
    path = f'{BASE}/incidents/{incident}/plan'
    status, plan = site('GET', path)
    assert status == 200 and plan['read'] == [] and plan['restricted_exists'] and 'Sổ nội bộ' not in json.dumps(plan, ensure_ascii=False)
    after = site('GET', f"{path}?seen={plan['next']['evidence_id']}")[1]
    assert after['read'] and after['stop_reason'] == 'ENOUGH_EVIDENCE'
    assert site('GET', path + '?seen=EV-x')[0] == 403


def test_context_of_another_package_is_refused(site):
    meta = site.api.dataset.parent / 'context/meta.json'
    body = json.loads(meta.read_text(encoding='utf-8'))
    meta.write_text(json.dumps(dict(body, package_digest='0' * 64)), encoding='utf-8')
    assert site('GET', BASE + '/overview')[0] == 409


def test_a_failed_read_is_reported_and_the_typed_copy_needs_a_choice(site, monkeypatch, tmp_path):
    monkeypatch.setenv('FINORA_VNPT_OCR', 'local')
    monkeypatch.setenv('FINORA_OCR_TESSDATA', str(tmp_path))
    status, body = site('POST', BASE + '/read-notice', head(site, 'request-1', sample_id='notice-qr-prefix'))
    assert status == 503 and (body['error'], body['reason']) == ('notice_unavailable', 'OCR_NOT_INSTALLED')
    assert site('POST', BASE + '/read-notice', head(site, 'request-2', sample_id='notice-qr-prefix', typed_copy='yes'))[0] == 400
    status, body = site('POST', BASE + '/read-notice', head(site, 'request-3', sample_id='notice-qr-prefix', typed_copy=True))
    assert status == 200 and body['ocr_mode'] == 'fixture' and body['scan_png'].startswith('iVBOR')
