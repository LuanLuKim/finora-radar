from base64 import b64encode
from types import SimpleNamespace

import pytest
from test_vnpt_discrepancy_api import DX, APPROVE, REVIEWER, doc, post_dx
from test_vnpt_discrepancy_bank import bank
from tests_vnpt_site import MID, site  # noqa: F401

from backend.orchestrator import discrepancies as dx
from backend.shared_state.zones import InMemoryZoneStore

AT = '2026-12-25T09:00:00+07:00'
DUE = '2026-12-25T10:00:00+07:00'
REF = 'K-12'
KEY = dict(shop_id=MID, source_account='provider-1', object_type='batch', business_id='K', origin_period='2026-12')
REQUIRED = ['bank_statement', 'settlements', 'settlement_lines']


def packet(**extra):
    return dict(dict(key=KEY, schema_version=1, revision=1, evidence_digest='snapshot-a', as_of=DUE,
                     due_at=DUE, next_check_at=None, currency='VND', expected_vnd=600000,
                     received_vnd=598019, allocated_vnd=598000, open_vnd=2000,
                     disposition='investigate', reason='short', rules_tried=['exact'], alternatives=[],
                     coverage=[dict(source_id=k, complete=True, through=DUE) for k in REQUIRED],
                     evidence=[dict(source_id='bank_statement', row_id=k, revision=1, allocated_vnd=v)
                               for k, v in [('a', 240000), ('b', 358000)]]), **extra)


def context(mid=MID):
    return dict(ctx=SimpleNamespace(merchant_id=mid), release=SimpleNamespace(merchant_id=mid, release_id='rel'))


def process(store, data, state=None, **options):
    from backend.orchestrator import published_discrepancies as pub
    return pub.receive(store, state or context(), data, required_sources=REQUIRED, period_ref=REF, **options)


def test_routes_sources_and_due_clock():
    store = InMemoryZoneStore()
    wait = packet(disposition='wait', as_of=AT, next_check_at=DUE)
    assert process(store, wait)['route'] == 'wait'
    from backend.orchestrator import published_discrepancies as pub
    assert pub.recheck(store, context(), AT) == []
    later = pub.recheck(store, context(), DUE)
    assert len(later) == 1 and later[0]['route'] == 'investigate'
    assert not pub.recheck(store, context(), DUE)
    assert process(store, wait)['case_id'] == later[0]['case_id']
    assert dx.overview(store, context())['case_count'] == 1
    matched = packet(disposition='matched', allocated_vnd=600000, received_vnd=600000, open_vnd=0)
    assert process(InMemoryZoneStore(), matched)['case_id'] is None
    missing = packet(disposition='missing_source', coverage=packet()['coverage'][1:])
    assert process(InMemoryZoneStore(), missing)['route'] == 'missing_source'
    conflict = process(InMemoryZoneStore(), dict(missing, disposition='investigate', reason='contradiction'))
    assert conflict['case_id'] and conflict['missing'] == ['bank_statement']
    assert process(InMemoryZoneStore(), packet(disposition='review_change'))['route'] == 'review_change'
    late = packet(disposition='wait', as_of=AT, coverage=[dict(c, through=AT) for c in wait['coverage']])
    other = InMemoryZoneStore()
    process(other, late)
    assert pub.recheck(other, context(), DUE)[0]['route'] == 'missing_source'
    assert dx.overview(other, context())['case_count'] == 0


def test_replay_erp_lost_ack_new_revision_and_shop():
    store = InMemoryZoneStore()
    first = process(store, packet(), origin='ERP')
    again = process(store, packet())
    assert first['case_id'] == again['case_id'] and again['existing']
    assert first['unallocated_vnd'] == 19
    changed = packet(revision=3, expected_vnd=600011, open_vnd=2011, evidence_digest='b')
    process(store, changed)
    assert process(store, packet(revision=2))['revision'] == 3
    assert process(store, dict(changed, reason='different'))['route'] == 'quarantine'
    assert process(store, changed)['route'] == 'quarantine'
    view = dx.case_file(store, context(), first['case_id'])
    assert view['result']['unexplained_vnd'] == 2011
    assert view['publication']['key'] == KEY and view['publication']['evidence'] == changed['evidence']
    with pytest.raises(PermissionError):
        process(store, packet(), context('other'))
    other = process(store, packet(key=dict(KEY, shop_id='other')), context('other'))
    assert other['case_id'] != first['case_id']


@pytest.mark.parametrize('bad', [dict(revision=True),dict(key={}),dict(as_of='2026-12-26'),
                                 dict(currency='USD'),dict(allocated_vnd=None),dict(open_vnd=1),
                                 dict(expected_vnd=0.1),dict(evidence=[{}]),dict(schema_version=True)])
def test_invalid_never_opens(bad):
    with pytest.raises(ValueError):
        process(InMemoryZoneStore(), packet(**bad))


def from_site(site):
    ctx, release = site.api.binding(MID)
    return site.api.workflow.store, dict(ctx=ctx, release=release)


def supplement():
    return dict(row_id='adj', source_id='partner', revision=1, period_ref=REF, amount_vnd=2000,
                contract_id='contract', effective_from=AT, effective_until='2027-01-01T00:00:00Z', incurred_at=DUE)


def test_closing_fee_then_withdrawal_and_late_claim(site):
    store, state = from_site(site)
    row = process(store, packet(), state, additional_fee=supplement())
    path = '/' + row['case_id']
    view = site('GET', DX + path)[1]
    assert view['result']['unexplained_vnd'] == view['result']['paid_later_vnd'] == 0
    assert view['result']['by_cause'][0]['cause'] == 'FEE' and not view['case']['order_ids']
    post_dx(site, dict(APPROVE, version_no=view['version_no']), path + '/decision', who=REVIEWER)
    process(store, packet(revision=2, evidence_digest='dropped'), state)
    process(store, packet(), state, additional_fee=supplement())
    new = site('GET', DX + path)[1]
    assert new['status'] == 'REOPENED' and new['result']['unexplained_vnd'] == 2000
    assert new['decisions'][0]['actor'] == REVIEWER and new['version_no'] > view['version_no']
    post_dx(site, dict(APPROVE, version_no=view['version_no']), path + '/decision', 409, REVIEWER)
    note = dict(doc(kind='CUSTOMER', key='complaint'), data=b64encode('Xin kiểm tra lại'.encode()).decode())
    assert post_dx(site, note, path + '/documents')['result']['disputed']
    assert site('GET', DX)[1]['case_count'] == 1


def test_credits_exact_period_and_surplus(site):
    store, state = from_site(site)
    path = '/' + process(store, packet(), state)['case_id'] + '/documents'
    line = f'26/12/2026 08:00:00,C,2000,,{REF}'
    assert not post_dx(site, bank(line + 'x'), path)['result']['paid_later_vnd']
    for _ in range(2):
        out = post_dx(site, bank(line), path)
        assert out['result']['paid_later_vnd'] == 2000 and out['result']['unexplained_vnd'] == 0
    process(store, packet(revision=2, evidence_digest='fee'), state, additional_fee=supplement())
    assert site('GET', DX + path[:-10])[1]['result']['surplus_vnd'] == 2000


def test_wait_retains_supplier_and_fresh_release_refreshes_once():
    from backend.orchestrator import published_discrepancies as pub
    store = InMemoryZoneStore()
    packet1 = packet(disposition='wait', as_of=AT)
    process(store, packet1, contributor=REVIEWER)
    cid = pub.recheck(store, context(), DUE)[0]['case_id']
    rows = dx._changes(store, MID, cid)
    with pytest.raises(dx.IndependentReviewerRequired):
        dx._independent(rows, REVIEWER)
    new = context()
    new['release'].release_id = 'rel2'
    assert not process(store, packet1, new)['existing']
    assert process(store, packet1, new)['existing']
    view = dx.case_file(store, new, cid)
    assert view['engine_release_id'] == 'rel2' and view['route'] == 'investigate'


def test_source_queue_is_visible_without_opening_case_and_quarantine_is_not_approved():
    store = InMemoryZoneStore()
    process(store, packet(disposition='missing_source', coverage=[]))
    board = dx.overview(store, context())
    assert not board['cases']
    item, = board['pending']
    assert item['key'] == KEY and set(item['missing']) == set(REQUIRED)
    assert item['open_vnd'] == 2000 and item['action'] == 'missing_source'
    process(store, packet(revision=2))
    assert dx.overview(store, context())['pending'] == []


def test_bad_contract_and_absorbed_fees_rejected():
    for change in [dict(period_ref='other'), dict(effective_until=DUE),
                   dict(source_id='bank_statement', row_id='a')]:
        with pytest.raises(ValueError):
            process(InMemoryZoneStore(), packet(), additional_fee=dict(supplement(), **change))


def test_partial_publication_rollback_and_retry(monkeypatch):
    store = InMemoryZoneStore()
    original = store.put
    def broken(zone, kind, *args, **kwargs):
        if kind == 'discrepancy_publication':
            raise OSError('interrupted')
        return original(zone, kind, *args, **kwargs)
    with monkeypatch.context() as m:
        m.setattr(store, 'put', broken)
        with pytest.raises(OSError):
            process(store, packet())
    assert not dx.overview(store, context())['cases']
    process(store, packet())
    assert dx.overview(store, context())['case_count'] == 1


def test_unlinked_same_amount_cannot_pay_twice_across_periods(site):
    from backend.orchestrator import published_discrepancies as pub
    store, state = from_site(site)
    cid = process(store, packet(), state)['case_id']
    post_dx(site, bank(f'26/12/2026 08:00:00,C,2000,,{REF}'), '/' + cid + '/documents')
    review = pub.receive(store, state, packet(revision=2, disposition='review_change'),
                         required_sources=REQUIRED, period_ref='replacement')
    assert review['route'] == 'review_change'
    view = site('GET', DX + '/' + cid)[1]
    assert view['result']['paid_later_vnd'] == 0
    assert view['result']['unexplained_vnd'] == 2000


def test_wait_does_not_disappear_without_due_date():
    from backend.orchestrator import published_discrepancies as pub
    store = InMemoryZoneStore()
    process(store, packet(disposition='wait', as_of=AT, due_at=None, next_check_at=DUE))
    row, = pub.recheck(store, context(), DUE)
    assert row['route'] == 'review_change' and row['case_id']
