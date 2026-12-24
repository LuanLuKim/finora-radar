"""Project a committed receipt onto the cases: every case, audit row and event commits together."""
from backend.shared_state.errors import VersionConflict

from .api import CASE_KIND, evaluate_outcomes, sync_cases
from .binding import PROPOSAL_KIND
from .lifecycle import repair_transition_audit
from .queries import sent_plan


def _awaits_refund(store, mid, entry, rid):
    """False once the refund is recorded and other obligations keep the case open, or when no refund was tracked."""
    state, key = entry['payload'], entry['key']
    if any(row['release_id'] == rid for row in state.get('prior_outcomes', ())):
        return False
    version = state['proposal_version']
    plans = [store.get('Z5', PROPOSAL_KIND, mid, key, version) if version else state.get('refund_origin'),
             *(sent_plan(store, mid, key, identity)[1] for identity in state.get('live_handoffs', ()))]
    return any(plan and plan['obligation_kind'] == 'refund_customer' for plan in plans)


def _ensure_outcomes(store, mid, task):
    """A resolved lifecycle without its matching event is still unfinished."""
    rid = task['release_id']
    cases = {entry['key']: entry for entry in store.list('Z6', CASE_KIND, mid)}
    closed = {key: entry for key, entry in cases.items() if entry['payload']['status'] == 'resolved'
              and (entry['payload'].get('outcome') or {}).get('release_id') == rid}
    for key in set(task['settled_orders']).difference(closed):
        if key not in cases or _awaits_refund(store, mid, cases[key], rid):
            raise VersionConflict('receipt did not close all settled refunds')
    if not closed:
        return
    events = store.outbox(mid, 'CaseOutcomeRecorded')
    for key, entry in closed.items():
        repair_transition_audit(store, entry)
        outcome = entry['payload']['outcome']
        matches = [row for row in events if row['subject_refs'] == [key] and row['attributes'].get('release_id') == rid]
        if not matches:
            matches = [store.emit('CaseOutcomeRecorded', mid, [key], outcome)]
        if len(matches) != 1 or not matches[0] or matches[0]['attributes'] != outcome:
            raise VersionConflict('missing or inconsistent case outcome')


def project_receipt(store, previous, release, ctx, task, expected_version):
    """Apply a publication under the merchant lock and leave incomplete projections retryable."""
    mid, rid = release.merchant_id, release.release_id
    if (previous.merchant_id != mid or previous.release_id != task['base_release_id']
            or rid != task['release_id']):
        raise VersionConflict('receipt bound to another base')
    with store.transaction(mid):
        sync_cases(store, previous)
        evaluate_outcomes(store, release, ctx=ctx, receipt=task)
        sync_cases(store, release)
        _ensure_outcomes(store, mid, task)
        store.put('Z6', 'ReceiptProjection', mid, rid, dict(task, pending=False), 'resolution',
                  expected_version, expected_release_id=rid)
