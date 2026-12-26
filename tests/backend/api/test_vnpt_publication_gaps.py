"""Regressions for merchant-scoped queues and incomplete v1 evidence."""
from dataclasses import replace

import pytest

from backend.orchestrator import discrepancies as dx, discrepancy_text, published_discrepancies as pub
from backend.shared_state.zones import InMemoryZoneStore
from test_vnpt_discrepancy_api import APPROVE, REVIEWER, post_dx
from test_vnpt_published import AT, DUE, KEY, context, packet, process
from backend.common.canonical import digest
from backend.financial_intelligence.reconciliation import SOURCES
from backend.financial_intelligence.reconciliation_store import publish
from tests_vnpt_c_bridge import Bridge, PATH
from tests_vnpt_site import MID, WHO, site  # noqa: F401


def absent(**changes):
    data = packet(allocated_vnd=None, received_vnd=None, open_vnd=None,
                  disposition='missing_source', reason='coverage_gap',
                  evidence=[dict(source_id='settlements', row_id=KEY['business_id'], revision=1)],
                  coverage=packet()['coverage'][1:])
    return dict(data, **changes)


def test_empty_then_mixed_queue_checks_shop(site):
    f = Bridge(site)
    actor = site.api.principal(WHO)
    others = [replace(actor, roles=roles) for roles in ({MID: 'manager'}, {'another': 'owner'}, {})]
    for stage in range(3):
        for stranger in others:
            with pytest.raises(PermissionError):
                dx.overview(f.store, f.state, stranger)
        view = dx.overview(f.store, f.state, actor)
        assert len(view['pending']) == int(stage >= 1)
        assert view['case_count'] == int(stage == 2)
        assert dx.overview(f.store, f.state)['pending'] == view['pending']
        if stage == 0:
            f.send(f.packet(f.rows, -2))
        elif stage == 1:
            other = Bridge(site, key='separate')
            other.send(other.packet(other.rows))


@pytest.mark.parametrize('total,delta', [(512671, 0), (998732, -3)])
def test_unknown_is_not_a_shortfall(site, total, delta):
    f = Bridge(site, (total, total // 2, total - total // 2 - 9, 9),
               key=str(total), start='2026-09-30T23:57:04+07:00')
    f.rows[1]['amount_vnd'] += delta
    p = f.packet(f.rows[:2], -5, missing=True)
    first = f.send(p)
    assert first['unallocated_vnd'] is None
    assert first['missing'] == [f.rows[2]['source_id']]
    assert f.send(p, origin='ERP')['existing']
    if not delta:
        assert first['check_at'] == f.clock(0)
        pub.recheck(f.store, f.state, f.clock(0))
        assert not pub.recheck(f.store, f.state, f.clock(1))
    item, = f.get('')['pending']
    assert item['action'] == ('investigate' if delta else 'missing_source')
    # At the deadline even previously complete feeds are five hours stale.
    assert item['open_vnd'] is None
    assert item['missing'] == (first['missing'] if delta else sorted(SOURCES))
    assert item['reason'] == p['reason'] and not f.get('')['cases']
    restored = f.send(f.packet(f.rows[2:], 2))
    assert f.get('/' + restored['case_id'])['result']['unexplained_vnd'] == f.gap
    assert not f.get('')['pending'] and f.send(p)['existing']


def verified_update(f, changes, hour, missing=False):
    # Source corrections need their own independent acceptance at A.
    approved = {}
    for old, new in changes:
        key = digest([old['source_id'], old['row_id']])
        selected = digest(new)
        approved[key] = dict(actor=REVIEWER, selected=selected, pin=digest([old, {selected: new}]))
    at = f.clock(hour)
    coverage = [dict(source_id=s, complete=True, through=at) for s in SOURCES if not missing or s != SOURCES[2]]
    packet, = publish(f.call.api.db, MID, f.account, [new for old, new in changes], coverage, at,
                      release_id=f.state['release'].release_id, approved=approved)
    code, saved = f.call('GET', f"{PATH}/{digest(packet['key'])}/{packet['revision']}")
    assert code == 200 and saved == packet
    return saved


def test_unknown_net_after_approval_then_recovery(site):
    f = Bridge(site, key='revision')
    original = f.packet(f.rows)
    cid = f.send(original, additional_fee=f.fee())['case_id']
    path = '/' + cid
    v = f.get(path)['version_no']
    post_dx(site, dict(APPROVE, version_no=v), path + '/decision', who=REVIEWER)
    header = dict(f.rows[0], revision=2)
    del header['net_vnd']
    unknown = verified_update(f, [(f.rows[0], header)], 2)
    assert unknown['expected_vnd'] is unknown['open_vnd'] is None
    assert f.send(unknown)['case_id'] == cid
    assert f.send(unknown)['existing'] and f.send(original)['existing']
    current, = f.get('')['cases']
    assert current['status'] == 'REOPENED' and current['work']['open_vnd'] is None
    assert current['result'] is None and current['case']['expected_amount'] is None
    assert f.get(path)['publication'] == unknown
    assert not discrepancy_text.read_new(f.store, f.state, cid)['calls']
    with pytest.raises(ValueError):
        dx.dossier(f.store, f.state, cid)
    post_dx(site, dict(APPROVE, version_no=v), path + '/decision', 409, REVIEWER)
    fresh = verified_update(f, [(header, dict(f.rows[0], revision=3))], 4)
    assert f.send(fresh)['case_id'] == cid
    view = f.get(path)
    assert view['status'] == 'REOPENED' and view['version_no'] > v
    assert view['result']['unexplained_vnd'] == f.gap
    assert view['publications'] == [original, unknown, fresh] and len(view['decisions']) == 1
    assert dx.dossier(f.store, f.state, cid)['case_id'] == cid


def test_partial_statement_after_approval_blocks_current_money(site):
    f = Bridge(site, key='gap')
    old = f.packet(f.rows)
    cid = f.send(old, additional_fee=f.fee())['case_id']
    path = '/' + cid
    version = f.get(path)['version_no']
    post_dx(site, dict(APPROVE, version_no=version), path + '/decision', who=REVIEWER)
    changed = [dict(r, revision=2, reference='different') for r in f.rows[2:]]
    p = verified_update(f, list(zip(f.rows[2:], changed)), 1, missing=True)
    assert p['received_vnd'] is None
    assert f.send(p)['case_id'] == cid
    current = f.get(path)
    assert current['status'] == 'REOPENED' and current['work']['action'] == 'missing_source'
    assert current['case']['received_amount'] is current['work']['open_vnd'] is None
    post_dx(site, dict(APPROVE, version_no=current['version_no']), path + '/decision', 409, REVIEWER)
    assert f.send(f.packet([], 2))['case_id'] == cid
    assert f.get(path)['result']['unexplained_vnd'] == f.total


@pytest.mark.parametrize('bad', [dict(allocated_vnd=0), dict(received_vnd=False), dict(open_vnd=0),
                                 dict(disposition='matched'), dict(reason=''), dict(coverage=packet()['coverage']),
                                 dict(evidence=packet()['evidence'])])
def test_inconsistent_absence_rejected(bad):
    store = InMemoryZoneStore()
    with pytest.raises(ValueError):
        process(store, absent(**bad))
    assert not dx.overview(store, context())['pending']


def test_absence_requires_explicit_null_and_recovers_after_rollback(monkeypatch):
    store = InMemoryZoneStore()
    data = absent(as_of=AT, next_check_at=DUE, disposition='wait')
    for field in ('received_vnd', 'allocated_vnd', 'expected_vnd', 'open_vnd'):
        with pytest.raises(ValueError):
            process(store, {k: v for k, v in data.items() if k != field})
    put = store.put

    def broken(zone, kind, *args, **kwargs):
        if kind == pub.HEAD:
            raise OSError('lost transaction')
        return put(zone, kind, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(store, 'put', broken)
        with pytest.raises(OSError):
            process(store, data)
    assert not dx.overview(store, context())['pending']
    assert not process(store, data)['existing']
    assert process(store, data)['existing']
    assert process(store, dict(data, evidence_digest='changed'))['route'] == 'quarantine'
    assert dx.overview(store, context())['pending'][0]['action'] == 'quarantine'
    assert process(store, packet(revision=2))['case_id']
