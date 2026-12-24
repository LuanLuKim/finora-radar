"""Preview a scoped source change through C02, then publish exactly what was confirmed."""
from __future__ import annotations

import hmac
import secrets
from dataclasses import replace
from datetime import datetime, timezone

from backend.common.canonical import canonical_json, sha256_hex
from backend.data_integration.refund_receipts import MAX_BYTES, supplement
from backend.financial_intelligence.model import IntegrityFailure
from backend.orchestrator.trials import monitor_release
from backend.governance.authz import require
from backend.policy_catalog import build_policy
from backend.resolution.receipts import project_receipt
from backend.shared_state.errors import DatabaseUnavailable, VersionConflict
from backend.shared_state.locking import merchant_lock

from .pipeline import MerchantResult, committed_snapshot, evaluate_snapshot, publication_body
from .routes import HttpError

# A preview is local to this backend process. Never accept row data or amounts computed by the browser.
_PREVIEW_KEY = secrets.token_bytes(32)
_AMOUNTS = ('original_vnd', 'settled_vnd', 'remaining_vnd', 'pending_vnd', 'max_new_request_vnd')


def restore_imports(db, fresh: MerchantResult, head: dict) -> MerchantResult:
    """A force-refresh may refresh the engine but must not roll back a merchant's supplements."""
    source = db.get_snapshot(fresh.merchant_id)
    if not source or source['snapshot_digest'] != head['snapshot_digest']:
        raise VersionConflict('source changed during refresh')
    saved = committed_snapshot(source['payload'])
    # The immutable package used as a base must still match the first receipt's input.
    first = next((a for a in saved.artifacts if a.name.startswith(('receipts/', 'imports/'))), None)
    kind = 'source_bundle' if first and first.name.startswith('imports/') else 'refund_csv'
    entry = first and db.get_artifact(fresh.merchant_id, 'Z1', kind, first.sha256)
    if not entry or entry['payload']['base_snapshot_digest'] != fresh.snapshot.snapshot_digest:
        raise VersionConflict('source package changed, reconcile imported receipts before switching packages')
    committed = db.get_release(head['release_id'])
    cutoff = datetime.fromisoformat(committed['payload']['as_of'])
    return evaluate_snapshot(replace(fresh.context, snapshot=saved, policy=build_policy(saved), as_of=cutoff))


def _validate(body, apply):
    fields = {'release_id', 'csv'} | ({'preview_id', 'confirm'} if apply else set())
    if (set(body) != fields or any(not isinstance(body[k], str) for k in fields - {'confirm'})
            or not body['release_id'] or (apply and (
                body['confirm'] is not True or not body['preview_id'] or not body['preview_id'].isascii()))):
        raise HttpError(400, 'invalid receipt request')
    try:
        if len(body['csv'].encode('utf-8')) > MAX_BYTES:
            raise HttpError(413, 'receipt_too_large')
    except UnicodeEncodeError as exc:
        raise HttpError(400, 'invalid UTF-8') from exc


def _impact(before, after, rows):
    """Use the engine's effective charge allocations, including the fully settled state."""
    old = {order.order_id: order.refund_balance for order in before.orders}
    new = {order.order_id: order.refund_balance for order in after.orders}
    changes = {}
    for row in rows:
        if row['action'] not in ('add', 'update'):
            continue
        oid = row['order_id']
        base, revised = old.get(oid) or {}, new.get(oid) or {}
        parts = {part['payment_id']: part for part in base.get('refund_allocations', ())}
        part = parts.get(row['payment_id'])
        if not part or not base.get('remaining_vnd'):
            row.update(action='error', unlinked=True,
                       message='Chưa xác định được khoản thu dư còn phải hoàn trên giao dịch này.')
        elif row['amount_vnd'] > part['remaining_vnd'] or revised.get('remaining_vnd') is None:
            row.update(action='error', message='Số tiền vượt phần còn phải hoàn hoặc mâu thuẫn với chứng từ khác.')
        else:
            changes[oid] = dict(order_id=oid, before={key: base[key] for key in _AMOUNTS},
                                after={key: revised[key] for key in _AMOUNTS})
    return list(changes.values())


def _base_release(api, mid, ctx, task):
    """Replay the exact source that existed before this import, never the mutable working directory."""
    raw = api.db.get_snapshot(mid, version=task['snapshot_version'] - 1)
    base = api.workflow.store.archived_release(mid, task['base_release_id'])
    if (not raw or not base or raw['snapshot_digest'] != task['base_snapshot_digest']
            or base['input_versions']['snapshot_digest'] != raw['snapshot_digest']):
        raise VersionConflict('receipt source missing or changed')
    snapshot = committed_snapshot(raw['payload'])
    result = evaluate_snapshot(replace(ctx, snapshot=snapshot, policy=build_policy(snapshot),
                                       as_of=datetime.fromisoformat(base['as_of'])))
    if result.release.release_id != task['base_release_id']:
        raise VersionConflict('cannot reconstruct the original receipt source')
    return result.release


def _project(api, mid, ctx, release, *, previous=None, saved=None):
    """Complete a committed publication. Called under the merchant lock, also during restart."""
    store = api.workflow.store
    rid = release.release_id
    try:
        marker = store.get_entry('Z6', 'ReceiptProjection', mid, rid)
        if marker and not marker['payload']['pending']:
            return True
        if marker:
            task = marker['payload']
        elif saved and saved['release_id'] == rid:
            # A replay can also repair an older DB created before durable work items.
            task = {field: saved[field] for field in (
                'receipt_id', 'actor', 'base_release_id', 'base_snapshot_digest', 'release_id', 'snapshot_version')}
            task['settled_orders'] = [r['order_id'] for r in saved['changes'] if r['after']['remaining_vnd'] == 0]
        else:
            return False
        store.require_active_release(mid, rid)
        previous = previous or _base_release(api, mid, ctx, task)
        project_receipt(store, previous, release, ctx, task, marker['version'] if marker else 0)
    except (DatabaseUnavailable, VersionConflict):
        return False
    # Tracking is a separate read model. A failed refresh must not undo or re-apply the receipt.
    # The durable event is also consumed on the next tracking read.
    try:
        monitor_release(store, release, lambda: api._order_view(mid)[1])
    except (DatabaseUnavailable, VersionConflict):
        pass
    return True


def _candidate(ctx, release, head, actor, text):
    rows, snapshot = supplement(ctx.snapshot, text, ctx.as_of, datetime.now(timezone.utc), head['snapshot_version'])
    changes = []
    result = None
    if snapshot:
        try:
            result = evaluate_snapshot(replace(ctx, snapshot=snapshot, policy=build_policy(snapshot)))
            changes = _impact(release, result.release, rows)
        except IntegrityFailure:
            for row in rows:
                if row['action'] != 'duplicate':
                    row.update(action='error', message='Chưa thể đối soát an toàn. Kiểm tra lại chứng từ gốc.')
    can_apply = bool(changes) and all(row['action'] != 'error' for row in rows)
    if any(row.get('unlinked') for row in rows):
        balances = {order.order_id: order.refund_balance for order in release.orders
                    if order.merchant_id == ctx.merchant_id}
        for row in rows:
            if row.get('unlinked'):
                balance = balances.get(row['order_id']) or {}
                row['verify_charges'] = [
                    {k: charge[k] for k in ('payment_id', 'provider_txn_id', 'remaining_vnd')}
                    for charge in balance.get('refund_allocations', ()) if charge['remaining_vnd'] > 0]
    binding = canonical_json([head, actor, sha256_hex(text), changes, result.release.release_id if result else None])
    token = hmac.digest(_PREVIEW_KEY, binding.encode(), 'sha256').hex()
    return dict(merchant_id=ctx.merchant_id, release_id=release.release_id, preview_id=token, can_apply=can_apply,
                applied=False, duplicate=all(row['action'] == 'duplicate' for row in rows),
                rows=rows, changes=changes if can_apply else []), result


def _retry(api, mid, actor, body):
    """Recover a lost confirmation reply without applying the same evidence a second time."""
    saved = api.workflow.store.get('Z1', 'refund_csv', mid, sha256_hex(body['csv']))
    if (not saved or saved['actor'] != actor or saved['preview_id'] != body['preview_id']
            or saved['base_release_id'] != body['release_id']):
        raise VersionConflict('stale preview')
    ctx, release = api.binding(mid)
    return dict(merchant_id=mid, release_id=release.release_id, preview_id=body['preview_id'],
                can_apply=False, applied=False, duplicate=True, rows=[], changes=[],
                projection_pending=saved['release_id'] == release.release_id and not _project(
                    api, mid, ctx, release, saved=saved))


def process_receipts(api, mid, principal, body, *, apply: bool) -> dict:
    if not principal or not principal.explicit:
        raise PermissionError('named principal required')
    require(principal, mid, 'investigate')
    _validate(body, apply)
    actor, text = principal.account_id, body['csv']
    with api._lock:
        ctx, release = api.binding(mid)
        head = api.db.active_release(mid)
        if (not head or head['release_id'] != release.release_id
                or head['snapshot_digest'] != ctx.snapshot.snapshot_digest):
            api.sync()
            raise VersionConflict('stale source')
        if body['release_id'] != release.release_id:
            if apply and head['has_receipts']:
                with merchant_lock(mid):
                    return _retry(api, mid, actor, body)
            raise VersionConflict('stale preview')

    # Reconciliation uses a new snapshot and can run without blocking other merchants.
    response, result = _candidate(ctx, release, head, actor, text)
    if not apply:
        if api.db.active_release(mid) != head:
            raise VersionConflict('source changed during preview')
        return response
    if not hmac.compare_digest(body['preview_id'], response['preview_id']):
        raise VersionConflict('preview does not match confirmation')
    if not response['can_apply']:
        if response['duplicate']:
            return response
        raise HttpError(400, 'invalid receipt batch')

    snapshot = result.snapshot
    artifact = snapshot.artifacts[-1]
    receipt = dict(merchant_id=mid, actor=actor, receipt_id=artifact.receipt_id,
                   sha256=artifact.sha256, csv=text, received_at=artifact.received_at.isoformat(),
                   preview_id=response['preview_id'], base_release_id=release.release_id,
                   base_snapshot_digest=head['snapshot_digest'], release_id=result.release.release_id,
                   snapshot_version=snapshot.snapshot_version, changes=response['changes'], rows=response['rows'])
    publication = publication_body(result, head, receipt)
    with api._lock, merchant_lock(mid):
        if api.binding(mid)[1].release_id != release.release_id:
            return _retry(api, mid, actor, body)
        try:
            api.db.publish(mid, publication)
        except (DatabaseUnavailable, VersionConflict):
            # Drop the cached projection and resolve against the active pointer on the next read.
            api._releases.pop(mid, None)
            api._index.clear()
            raise
        api._releases[mid] = result
        api._index[mid] = api._entry(result.view)
        api._order_facts.pop(mid, None)
        response.update(release_id=result.release.release_id, applied=True, can_apply=False,
                        projection_pending=not _project(api, mid, result.context, result.release, previous=release))
        return response
