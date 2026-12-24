"""Store and revoke explicit purpose-specific owner consent."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Literal

from backend.shared_state.errors import VersionConflict
from backend.contracts import ConsentRecord
from backend.shared_state.zones import ZoneStore

from .audit import record_audit
from .authz import require
from .identity import Principal

Purpose = Literal['financing_share', 'bank_service_offer']


def _entry(store: ZoneStore, merchant_id: str, purpose: Purpose) -> dict | None:
    if purpose not in ('financing_share', 'bank_service_offer'):
        raise ValueError('unsupported consent purpose')
    return store.get_entry('Z9', 'consent', merchant_id, purpose)


def get_consent(store: ZoneStore, merchant_id: str, principal: Principal, purpose: Purpose) -> ConsentRecord | None:
    require(principal, merchant_id, 'read')
    entry = _entry(store, merchant_id, purpose)
    return ConsentRecord.from_dict(entry['payload']) if entry else None


def require_active(store, merchant_id, principal, purpose, expected_version):
    require(principal, merchant_id, 'consent')
    entry = _entry(store, merchant_id, purpose)
    record = entry['payload'] if entry else {}
    if (record.get('merchant_id') != merchant_id or record.get('purpose') != purpose
            or not record.get('granted_at') or record.get('revoked_at', True) is not None):
        raise ConsentRequired()
    if entry['version'] != expected_version:
        raise VersionConflict('consent version changed')


class ConsentRequired(PermissionError):
    """No live grant for this merchant and purpose."""


def grant_consent(store: ZoneStore, merchant_id: str, principal: Principal, purpose: Purpose, *,
                  at: str | None = None) -> ConsentRecord:
    require(principal, merchant_id, 'consent')
    entry = _entry(store, merchant_id, purpose)
    if entry and not entry['payload']['revoked_at']:
        raise VersionConflict('consent is already active')
    record = ConsentRecord(merchant_id, purpose, principal.account_id, at or datetime.now(timezone.utc).isoformat())
    with store.transaction(merchant_id):
        store.put('Z9', 'consent', merchant_id, purpose, record.to_dict(), 'governance', entry['version'] if entry else 0)
        record_audit(store, merchant_id, principal, 'consent_granted', purpose, {})
        store.emit('ConsentGranted', merchant_id, [purpose], record.to_dict())
    return record


def revoke_consent(store: ZoneStore, merchant_id: str, principal: Principal, purpose: Purpose, *,
                   at: str | None = None) -> ConsentRecord:
    require(principal, merchant_id, 'consent')
    entry = _entry(store, merchant_id, purpose)
    if entry is None or entry['payload']['revoked_at'] is not None:
        raise VersionConflict('no active consent to revoke')
    record = replace(ConsentRecord.from_dict(entry['payload']), revoked_at=at or datetime.now(timezone.utc).isoformat())
    with store.transaction(merchant_id):
        store.put('Z9', 'consent', merchant_id, purpose, dict(record.to_dict(), revoked_by=principal.account_id),
                  'governance', entry['version'])
        record_audit(store, merchant_id, principal, 'consent_revoked', purpose, {})
        store.emit('ConsentRevoked', merchant_id, [purpose], record.to_dict())
    return record
