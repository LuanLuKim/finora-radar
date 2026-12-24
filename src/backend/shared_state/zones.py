"""Merchant-scoped artifact storage and component write authority."""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import RLock
from types import MappingProxyType
from typing import TypedDict
from uuid import uuid4

from .errors import VersionConflict
from .locking import merchant_lock

ZONE_OWNERS = MappingProxyType({
    'Z1': 'data_integration', 'Z2': 'policy_catalog', 'Z3': 'financial_intelligence',
    'Z4a': 'investigation', 'Z4b': 'investigation', 'Z5': 'recovery', 'Z6': 'resolution',
    'Z7a': 'channel_review', 'Z7b': 'channel_review', 'Z7c': 'orchestrator', 'Z8': 'orchestrator',
    'Z9': 'governance', 'Z10': 'orchestrator', 'Z11': 'knowledge',
})

INTERNAL_ZONE_OWNERS = MappingProxyType({'AI': 'agents'})

def validate_artifact_write(merchant_id: str, zone: str, author: str, payload: dict) -> None:
    if not author or ZONE_OWNERS.get(zone, INTERNAL_ZONE_OWNERS.get(zone)) != author:
        raise PermissionError('module cannot write this zone')
    if not merchant_id or not isinstance(payload, dict):
        raise ValueError('artifact requires a merchant and object payload')
    pending = [payload]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if 'merchant_id' in value and value['merchant_id'] != merchant_id:
                raise PermissionError('artifact payload outside merchant scope')
            pending.extend(value.values())
        elif isinstance(value, (list, tuple)):
            pending.extend(value)


class ActiveGuard(TypedDict):
    """Require an exact active version. Zero requires that the key is still absent."""
    zone: str
    kind: str
    key: str
    version: int


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ZoneStore:
    """Artifact API over the application's embedded database."""

    def __init__(self, db) -> None:
        self._db = db

    @contextmanager
    def transaction(self, merchant_id: str):
        """Commit state, audit and event together for one merchant. Any exception rolls all of them back.

        The merchant lock is always taken before the database. Never call a model, a provider or
        anything that takes the API lock inside the block.
        """
        with merchant_lock(merchant_id), self._db.transaction():
            yield self

    def archived_release(self, mid: str, release_id: str) -> dict | None:
        read = getattr(self._db, 'get_release', None)
        record = read(release_id) if read else None
        if record and record['merchant_id'] == mid:
            data = record['payload']
            if data['merchant_id'] == mid and data['release_id'] == release_id:
                return data
        return None

    def is_active_release(self, mid: str, release_id: str) -> bool:
        read_head = getattr(self._db, 'active_release', None)
        head = read_head(mid) if read_head else {'release_id': release_id}
        return bool(head and head['release_id'] == release_id)

    def require_active_release(self, mid: str, release_id: str) -> None:
        """Check the committed financial head under the same merchant lock as the write."""
        if not self.is_active_release(mid, release_id):
            raise VersionConflict('financial evidence changed, reload the case')

    def put(self, zone: str, kind: str, merchant_id: str, key: str, payload: dict, author: str,
            expected_version: int | None = None, *, expected_revision: int | None = None,
            active_guard: ActiveGuard | None = None, expected_release_id: str | None = None) -> dict:
        validate_artifact_write(merchant_id, zone, author, payload)
        if not all(isinstance(part, str) and part for part in (merchant_id, kind, key)):
            raise ValueError('artifact identity must be nonempty')
        for expected in (expected_version, expected_revision):
            if expected is not None and (type(expected) is not int or expected < 0):
                raise ValueError('CAS must be a nonnegative integer')
        if expected_release_id is not None and (not isinstance(expected_release_id, str) or not expected_release_id):
            raise ValueError('invalid expected financial release')
        return self._db.put_artifact(merchant_id, zone, kind, key, dict(
            payload=payload, author=author, expected_version=expected_version,
            expected_revision=expected_revision, active_guard=active_guard, expected_release_id=expected_release_id))

    def get_entry(self, zone: str, kind: str, merchant_id: str, key: str,
                  version: int | None = None) -> dict | None:
        return self._db.get_artifact(merchant_id, zone, kind, key, version)

    def get(self, zone: str, kind: str, merchant_id: str, key: str, version: int | None = None) -> dict | None:
        entry = self.get_entry(zone, kind, merchant_id, key, version)
        return entry['payload'] if entry is not None else None

    def list(self, zone: str, kind: str, merchant_id: str, prefix: str = '') -> list[dict]:
        return self._db.list_artifacts(merchant_id, zone, kind, prefix)

    def history(self, zone: str, kind: str, merchant_id: str, key: str) -> list[dict]:
        return self._db.list_artifacts(merchant_id, zone, kind, key=key)

    def audit(self, merchant_id: str, actor: str, action: str, subject_ref: str, detail: dict) -> dict:
        return self._db.append_audit(dict(merchant_id=merchant_id, actor=actor, action=action,
                                          subject_ref=subject_ref, detail=detail))

    def audit_trail(self, merchant_id: str, subject_ref: str | None = None) -> list[dict]:
        return self._db.list_audit(merchant_id, subject_ref)

    def emit(self, event: str, merchant_id: str, subject_refs: list[str], attributes: dict) -> dict:
        return self._db.append_outbox(dict(event=event, merchant_id=merchant_id,
                                           subject_refs=subject_refs, attributes=attributes))

    def outbox(self, merchant_id: str, event: str | None = None) -> list[dict]:
        return self._db.list_outbox(merchant_id, event)


class _MemoryDatabase:
    def __init__(self) -> None:
        self.entries: dict[tuple[str, str, str, str], list[dict]] = {}
        self.audit_log: list[dict] = []
        self.events: list[dict] = []
        self.lock = RLock()
        self._undo: list | None = None

    @contextmanager
    def transaction(self):
        with self.lock:
            if self._undo is not None:
                yield self
                return
            self._undo = []
            try:
                yield self
            except BaseException:
                for revert in reversed(self._undo):
                    revert()
                raise
            finally:
                self._undo = None

    def _record_undo(self, revert) -> None:
        if self._undo is not None:
            self._undo.append(revert)

    def put_artifact(self, mid: str, zone: str, kind: str, key: str, body: dict) -> dict:
        with self.lock:
            guard = body['active_guard']
            if guard is not None:
                current = self.get_artifact(mid, guard['zone'], guard['kind'], guard['key'])
                if type(guard['version']) is not int or (current['version'] if current else 0) != guard['version']:
                    raise VersionConflict('referenced artifact is no longer active')
            identity = (mid, zone, kind, key)
            versions = self.entries.get(identity, [])
            previous = len(versions)
            if any(body[name] not in (None, previous) for name in ('expected_version', 'expected_revision')):
                raise VersionConflict('artifact version conflict')
            raw = json.dumps(body['payload'], ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
            receipt = dict(version=previous + 1, revision=previous + 1)
            versions.append(dict(merchant_id=mid, zone=zone, kind=kind, key=key, **receipt,
                                 digest=hashlib.sha256(raw.encode()).hexdigest(), author=body['author'],
                                 payload=json.loads(raw), created_at=_now(), supersedes=previous or None))
            self.entries[identity] = versions
            self._record_undo(versions.pop if previous else lambda: self.entries.pop(identity))
            return receipt

    def get_artifact(self, mid: str, zone: str, kind: str, key: str, version: int | None = None) -> dict | None:
        entries = self.list_artifacts(mid, zone, kind, key=key)
        return next((entry for entry in reversed(entries) if version in (None, entry['version'])), None)

    def list_artifacts(self, mid: str, zone: str, kind: str, prefix: str = '', *, key: str | None = None) -> list[dict]:
        with self.lock:
            entries = (self.entries.get((mid, zone, kind, key), []) if key is not None else
                       [versions[-1] for identity, versions in sorted(self.entries.items())
                        if identity[:3] == (mid, zone, kind) and identity[3].startswith(prefix)])
            return json.loads(json.dumps(entries))

    def _append(self, records: list[dict], body: dict, **metadata: str) -> dict:
        with self.lock:
            record = json.loads(json.dumps({**body, **metadata}))
            records.append(record)
            self._record_undo(records.pop)
            return json.loads(json.dumps(record))

    def append_audit(self, body: dict) -> dict:
        return self._append(self.audit_log, body, audit_id=uuid4().hex, at=_now())

    def list_audit(self, mid: str, subject_ref: str | None = None) -> list[dict]:
        with self.lock:
            return json.loads(json.dumps([row for row in self.audit_log if row['merchant_id'] == mid
                                          and subject_ref in (None, row['subject_ref'])]))

    def append_outbox(self, body: dict) -> dict:
        return self._append(self.events, body, event_id=uuid4().hex, committed_at=_now())

    def list_outbox(self, mid: str, event: str | None = None) -> list[dict]:
        with self.lock:
            return json.loads(json.dumps([row for row in self.events if row['merchant_id'] == mid
                                          and event in (None, row['event'])]))


class InMemoryZoneStore(ZoneStore):
    """Isolated JSON store with the same version semantics as SQLite."""

    def __init__(self) -> None:
        self._db = _MemoryDatabase()
