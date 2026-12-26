from dataclasses import replace
from test_vnpt_discrepancy_api import (APPROVE, DX, SCOPED, FEE, ADJUST, REVIEWER, doc, post_dx)
from test_vnpt_published import from_site
from tests_vnpt_site import WHO, site  # noqa: F401

import pytest
from backend.orchestrator import discrepancies as dx


def test_transfer_absence_review_overdue_and_history(site, monkeypatch):
    monkeypatch.setattr(dx, '_now', lambda: '2026-12-27T12:00:00Z')
    cid = post_dx(site, SCOPED)['case_id']
    path = '/' + cid
    post_dx(site, doc(FEE, ADJUST), path + '/documents')
    assign = dict(recipient='ACC-KHOA', reviewer=REVIEWER, due_at='2026-12-27T11:00:00Z',
                  note='Đổi ca', version_no=1)
    post_dx(site, dict(assign, reviewer=WHO), path + '/assign', 400)
    post_dx(site, dict(assign, reviewer='ACC-KHOA'), path + '/assign', 400)
    post_dx(site, dict(assign, recipient='unknown'), path + '/assign', 403)
    assigned = post_dx(site, assign, path + '/assign')
    assert assigned['assignment']['recipient'] == 'ACC-KHOA'
    post_dx(site, dict(APPROVE, version_no=1), path + '/decision', 403, 'ACC-KHOA')
    handover = dict(assign, recipient=WHO, note='Người trực vắng, chuyển ca')
    post_dx(site, handover, path + '/assign')
    assert site('GET', DX + path, who='ACC-KHOA')[0] == 403
    assert site('GET', DX + path + '/dossier', who='ACC-KHOA')[0] == 403
    assert not site('GET', DX, who='ACC-KHOA')[1]['cases']
    view = site('GET', DX + path, who=REVIEWER)[1]
    assert view['work']['overdue'] and view['work']['action'] == 'review'
    assert view['work']['open_vnd'] == 0 and len(view['assignments']) == 2
    assert view['work']['first_seen'] == assigned['work']['first_seen']
    post_dx(site, dict(APPROVE, version_no=1), path + '/decision', who=REVIEWER)
    board = site('GET', DX)[1]
    work = board['cases'][0]['work']
    assert work['action'] == 'verify_outcome' and not work['posted'] and not work['sent']
    assert work['paid_later_vnd'] == 0


def test_service_refuses_implicit_or_wrong_shop_even_without_http(site):
    store, state = from_site(site)
    cid = post_dx(site, SCOPED)['case_id']
    post_dx(site, doc(FEE, ADJUST), '/' + cid + '/documents')
    user = site.api.principal(REVIEWER)
    view = dx.case_file(store, state, cid)
    body = dict(APPROVE, version_no=1, release_id=view['release_id'], expected_version=view['version'],
                request_id='wrong-principal')
    for bad in (replace(user, explicit=False), replace(user, roles={}), replace(user, roles={view['merchant_id']:'importer'})):
        with pytest.raises(PermissionError):
            dx.decide(store, state, bad, cid, body)


def test_csv_lost_ack_cannot_bypass_reassignment(site):
    from test_vnpt_discrepancy_api import CASE
    head = site('GET', DX)[1]
    csv = ','.join(CASE) + '\n' + ','.join(map(str, CASE.values())) + '\n'
    request = dict(csv=csv, release_id=head['release_id'], expected_version=head['version'], request_id='csv-lost-ack')
    code, result = site('POST', DX, request, who='ACC-KHOA')
    assert code == 200
    path = '/' + result['cases'][0]['case_id']
    post_dx(site, dict(recipient=WHO, reviewer=REVIEWER, due_at='2026-12-27T11:00:00Z',
                       note='Đổi ca', version_no=0), path + '/assign')
    assert site('POST', DX, request, who='ACC-KHOA')[0] == 403
