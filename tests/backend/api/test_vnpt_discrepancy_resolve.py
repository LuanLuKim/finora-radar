from test_vnpt_discrepancy_api import ADJUST, APPROVE, AT, DX, FEE, REVIEWER, SCOPED, doc, post_dx
from tests_vnpt_site import MID, WHO, site  # noqa: F401

from backend.orchestrator import discrepancies as dx

THIRD = 'ACC-KHOA'


def uploaded(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    post_dx(site, doc(FEE, ADJUST), path + '/documents')
    return path


def resolve(site, path, event, who=REVIEWER, status=200):
    return post_dx(site, dict(event_digest=event['digest'], note='Đã đối chiếu bản gốc'),
                   path + '/resolve', status, who)


def test_contributors_cannot_resolve_or_approve_even_after_more_files(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    post_dx(site, doc(FEE), path + '/documents', who=REVIEWER)
    post_dx(site, doc(ADJUST, key='bank', kind='BANK'), path + '/documents')
    post_dx(site, dict(APPROVE, version_no=2), path + '/decision', 400, REVIEWER)
    file = site('GET', DX + path)[1]
    event = file['events'][0]
    for actor in (REVIEWER, WHO):
        resolve(site, path, event, actor, 400)
    assert post_dx(site, dict(APPROVE, version_no=2), path + '/decision', who=THIRD)['status'] == 'APPROVED'


def test_dispute_and_letter_resolved_by_named_independent_reviewer(site):
    path = uploaded(site)
    first = site('GET', DX + path)[1]
    dispute = dict(kind='dispute', refers=first['documents'][0]['doc_id'], note='Cần kiểm tra')
    post_dx(site, dict(events=[dispute]), path + '/events', who=REVIEWER)
    post_dx(site, dict(doc(key='note', kind='NOTE'), data='bm90ZQ=='), path + '/documents')
    view = site('GET', DX + path)[1]
    assert view['result']['status'] == 'OPEN' and len(view['result']['disputed']) == 2
    for event in view['events'][-2:]:
        resolve(site, path, event, REVIEWER, 400)
        out = resolve(site, path, event, THIRD)
    assert out['result']['status'] == 'EXPLAINED' and out['version_no'] == 5
    resolve(site, path, event, THIRD, 400)
    post_dx(site, dict(APPROVE, version_no=5), path + '/decision', 400, REVIEWER)
    post_dx(site, dict(APPROVE, version_no=5), path + '/decision', who=THIRD)
    saved = site('GET', DX + path)[1]
    assert len(saved['events']) == 4 and len(saved['resolutions']) == 2
    assert all(r['actor'] == THIRD and r['note'] for r in saved['resolutions'])
    assert saved['decisions'][0]['actor'] == THIRD


def seed_legacy(site, path, events):
    """Simulate immutable pre-upgrade records that can no longer be submitted over HTTP."""
    store, cid = site.api.workflow.store, path[1:]
    with store.transaction(MID):
        rows = dx._changes(store, MID, cid)
        change = dict(case_id=cid, actor=WHO, at=AT, events=events)
        dx._recompute(rows, change, [e['event_id'] for e in events])
        store.put(dx.ZONE, dx.CHANGE, MID, f'{cid}/{len(rows)+1:012d}', change, 'orchestrator', expected_version=0)


def test_untrusted_assertion_bad_reference_identity_and_orphan(site):
    path = uploaded(site)
    original = site('GET', DX + path)[1]['events'][0]
    note = dict(event_id='N', kind='assert', cause='FEE', amount_vnd=50000, source='CUSTOMER', at=AT, received_at=AT)
    dispute = dict(note, event_id='P', kind='dispute', cause='', amount_vnd=0, refers=original['event_id'])
    undo = dict(dispute, event_id='W', kind='withdraw', refers='P')
    typo = dict(note, event_id=original['event_id'], source='CONTRACT', amount_vnd=1)
    orphan = dict(undo, event_id='X', refers='NEVER')
    seed_legacy(site, path, [note, dispute, undo, typo, orphan])
    before = site('GET', DX + path)[1]
    assert before['status'] == 'CONFLICT' and before['result']['waiting_for'] == ['NEVER']
    assert len({e['digest'] for e in before['events']}) == 7
    for event in reversed(before['events'][2:]):
        out = resolve(site, path, event)
    assert out['version_no'] == before['version_no'] + 5
    assert out['result']['status'] == 'EXPLAINED' and out['result']['explained_vnd'] == 350000
    assert post_dx(site, dict(APPROVE, version_no=out['version_no']), path + '/decision', who=REVIEWER)['status'] == 'APPROVED'
    after = site('GET', DX + path)[1]
    assert after['events'] == before['events'] and after['versions'][:2] == before['versions']
    assert len(after['resolutions']) == 5


def test_rejected_case_can_be_reviewed_again_after_correction(site):
    path = uploaded(site)
    post_dx(site, dict(APPROVE, decision='reject', version_no=1), path + '/decision', who=REVIEWER)
    post_dx(site, doc(FEE), path + '/documents')
    new = post_dx(site, doc(FEE, ADJUST), path + '/documents')
    assert post_dx(site, dict(APPROVE, version_no=new['version_no']), path + '/decision', who=REVIEWER)['status'] == 'APPROVED'
    assert len(site('GET', DX + path)[1]['decisions']) == 2


def test_legacy_money_without_proof_requires_replacement(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    seed_legacy(site, path, [dict(event_id='X', kind='assert', cause='PARTNER_OWES', amount_vnd=350000,
                                  source='ENGINE', at=AT, received_at=AT)])
    post_dx(site, dict(APPROVE, version_no=1), path + '/decision', 400, REVIEWER)
    resolve(site, path, site('GET', DX + path)[1]['events'][0])
    new = post_dx(site, doc(FEE, ADJUST), path + '/documents')
    assert post_dx(site, dict(APPROVE, version_no=new['version_no']), path + '/decision', who=REVIEWER)['status'] == 'APPROVED'


def test_unbacked_engine_and_repeated_bare_money_cannot_close_even_in_core():
    from backend.investigation.discrepancy import Event, settle
    bare = [Event(k, 'assert', 'FEE', 100000, 'CONTRACT', AT, AT) for k in ('F1', 'F2')]
    assert settle(200000, bare)['status'] == 'CONFLICT'
    claim = Event('X', 'assert', 'PARTNER_OWES', 350000, 'ENGINE', AT, AT)
    result = settle(350000, [claim])
    assert result['status'] != 'EXPLAINED' and result['explained_vnd'] == 0
