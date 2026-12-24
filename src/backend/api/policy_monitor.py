"""Opt-in S10 checks for already registered, public provider pages only."""
from __future__ import annotations

from contextlib import nullcontext
import logging
from math import isfinite
import os
from threading import TIMEOUT_MAX

from backend.governance import policy_sources as ledger
from backend.governance.audit import record_audit
from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.policy_intake import external, library
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock
from .account import ACCOUNT_ID
from .background import run_every


SYSTEM = 'SYSTEM-POLICY-MONITOR'
_LOG = logging.getLogger(__name__)


def _site(row, mid):
    # Earlier UI records persist the registry URL and its derived ID, not external_id.
    # Never pass a stored URL (or the title/text of an uploaded file) to the transport.
    if (row.get('merchant_id') != mid or row.get('source_kind') != 'public_policy'
            or row.get('superseded') or not row.get('url')):
        return None
    site = next((s for s in external.SITES if s['url'] == row['url']
                 and s['provider_code'] == row['provider_code']), None)
    if not site or row.get('external_id', site['id']) != site['id']:
        return None
    expected = 'SRC-' + ledger.fingerprint([mid, row['contract_id'], 'public_policy', site['url']])[:24]
    return site if row['id'] == expected else None


def _authorized(api, mid, registered_by):
    owner = api.principal(ACCOUNT_ID)
    if not owner.explicit or owner.account_id != ACCOUNT_ID or owner.roles.get(mid) != 'owner':
        raise PermissionError('outside owner scope')
    if not registered_by or registered_by == SYSTEM:
        raise PermissionError('no human registration')
    actor = owner if registered_by == ACCOUNT_ID else api.principal(registered_by)
    if not actor.explicit or actor.account_id != registered_by:
        raise PermissionError('invalid registration')
    require(actor, mid, 'propose')


def _refresh(api, mid, row, counts, stop):
    site = _site(row, mid)
    if not site:
        return 'skipped'
    registered_by = row.get('registered_by') if row['added_by'] == SYSTEM else row['added_by']
    _authorized(api, mid, registered_by)
    ctx, release = api.binding(mid)
    if ctx.merchant_id != mid or release.merchant_id != mid or not release.may_activate:
        return 'skipped'
    store = api.workflow.store
    # Narrow system identity for this one public-source publication. Do not attribute
    # an automated change to a person who only registered the original URL.
    system = Principal(SYSTEM, 'Finora', {mid: 'accountant'})
    body = dict(contract_id=row['contract_id'], external_id=site['id'], release_id=release.release_id)
    counts['checked'] += 1
    updated, observed, duplicate = library.prepare(store, ctx, release, system, body)
    if duplicate or updated['sha256'] == row['sha256']:
        return 'unchanged'
    if (_site(updated, mid) != site or updated['id'] != row['id']
            or updated['version'] != row['version'] + 1 or updated['previous_sha256'] != row['sha256']
            or updated['release_id'] != release.release_id):
        return 'skipped'
    # The store-access endpoint holds the API lock. Take it only for the final
    # authorization and write, in the same order as refreshes of the API index.
    with getattr(api, '_lock', nullcontext()), merchant_lock(mid):
        _authorized(api, mid, registered_by)
        current = api.binding(mid)[1]
        if (current.release_id != release.release_id or current.merchant_id != mid
                or not current.may_activate):
            return 'skipped'
        if stop and stop.is_set():
            return 'skipped'
        updated.update(registered_by=registered_by, external_id=site['id'])
        ledger.publish(store, mid, system, updated, observed)
        record_audit(store, mid, system, 'policy_source_refreshed', updated['id'],
                     dict(external_id=site['id'], registered_by=registered_by,
                          previous_sha256=row['sha256'], sha256=updated['sha256'], version=updated['version']))
    return 'changed'


def refresh_registered(api, mids, *, _stop=None):
    """Check the requested subset, or all currently owned stores when mids is None."""
    counts = dict(checked=0, changed=0, unchanged=0, skipped=0, failed=0)
    try:
        owner = api.principal(ACCOUNT_ID)
    except PermissionError:
        counts['skipped'] = 1
        return counts
    for mid in dict.fromkeys(owner.roles if mids is None else mids):
        if _stop and _stop.is_set():
            break
        if not owner.explicit or owner.account_id != ACCOUNT_ID or owner.roles.get(mid) != 'owner':
            counts['skipped'] += 1
            continue
        try:
            rows = ledger.records(api.workflow.store, mid)
        except Exception:
            counts['failed'] += 1
            continue
        for row in rows:
            if _stop and _stop.is_set():
                return counts
            try:
                result = _refresh(api, mid, row, counts, _stop)
            except (PermissionError, VersionConflict):
                result = 'skipped'
            except Exception:
                # One unavailable or malformed page must not interrupt the other stores.
                result = 'failed'
            counts[result] += 1
    return counts


def start_monitor(api):
    """Wait a full interval before the first request. Invalid or absent settings disable it."""
    try:
        hours = float(os.getenv('FINORA_POLICY_REFRESH_HOURS', '0'))
    except ValueError:
        hours = 0
    if not isfinite(hours) or hours <= 0:
        return lambda: None

    def refresh(stopping):
        counts = refresh_registered(api, None, _stop=stopping)
        if counts['failed']:
            _LOG.warning('Public policy refresh failures: %d', counts['failed'])

    return run_every('policy-monitor', min(TIMEOUT_MAX, max(1, hours) * 3600), refresh)
