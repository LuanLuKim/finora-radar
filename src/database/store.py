"""Embedded SQLite store. The application opens it in-process; nothing else reads or writes the file.

Payloads are opaque JSON: this tier stores, versions and serves them. ``transaction`` groups several
writes so that a case change, its audit row and its event are committed together or not at all.
"""
from __future__ import annotations

import json
import hashlib
import sqlite3
import threading
from contextlib import contextmanager
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import Path

from backend.shared_state.errors import DatabaseUnavailable, VersionConflict
from backend.shared_state.zones import validate_artifact_write

SCHEMA = Path(__file__).with_name("schema.sql")
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "var" / "finora.sqlite"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _plain(value):
    """Detach a caller's object: keys become text and tuples lists, exactly as they are stored."""
    return json.loads(json.dumps(value, ensure_ascii=False))


# Outputs computed from one financial release. The insert re-checks that the release is still active.
_RELEASE_BOUND = frozenset({'Z4a', 'Z5', 'Z7a', 'Z7b'})
_ACCESS = ('owner', 'manager', 'accountant', 'importer')


class Store:
    def __init__(self, path: str | Path) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        if str(path) != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA.read_text(encoding="utf-8"))
        self._lock = threading.RLock()
        self._tx(self._migrate_memberships)
        self._tx(self._start_audit_chain)

    @staticmethod
    def _migrate_memberships(connection: sqlite3.Connection) -> None:
        schema = connection.execute("SELECT sql FROM sqlite_master WHERE name='account_merchants'").fetchone()[0]
        if "'importer'" in schema:
            return
        connection.execute('ALTER TABLE account_merchants RENAME TO account_merchants_legacy')
        connection.execute("CREATE TABLE account_merchants (account_id TEXT NOT NULL, merchant_id TEXT NOT NULL, "
                           "access TEXT NOT NULL CHECK(access IN ('owner', 'manager', 'accountant', 'importer')), "
                           "position INTEGER NOT NULL, PRIMARY KEY(account_id, merchant_id))")
        connection.execute('INSERT INTO account_merchants SELECT account_id, merchant_id, access, position '
                           'FROM account_merchants_legacy')
        connection.execute('DROP TABLE account_merchants_legacy')

    def put_artifact(self, mid: str, zone: str, kind: str, key: str, body: dict) -> dict:
        validate_artifact_write(mid, zone, body['author'], body['payload'])
        identity = (mid, zone, kind, key)
        content = _plain(body['payload'])
        pinned = body.get('expected_release_id')
        if pinned is None and zone in _RELEASE_BOUND:
            pinned = content.get('release_id') or None
        payload = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        digest = hashlib.sha256(payload.encode()).hexdigest()

        def write(connection: sqlite3.Connection) -> dict:
            select = ('SELECT version, revision FROM active_pointers '
                      'WHERE merchant_id=? AND zone=? AND kind=? AND artifact_key=?')
            version, revision = connection.execute(select, identity).fetchone() or (0, 0)
            # Check the financial pin inside the same transaction as the artifact
            # insert, including when an import publishes a release meanwhile.
            if pinned is not None:
                active = connection.execute('SELECT release_id FROM active_release WHERE merchant_id=?',
                                            (mid,)).fetchone()
                if not active or active[0] != pinned:
                    raise VersionConflict('financial evidence changed, reload the case')
            guard = body.get('active_guard')
            if guard and guard.get('merchant_id', mid) != mid:
                raise PermissionError('artifact guard outside merchant scope')
            if guard is not None:
                current = connection.execute(select, (mid, guard['zone'], guard['kind'], guard['key'])).fetchone()
                if type(guard['version']) is not int or (current[0] if current else 0) != guard['version']:
                    raise VersionConflict('referenced artifact is no longer active')
            for name, actual in (('expected_version', version), ('expected_revision', revision)):
                expected = body.get(name)
                if expected is not None:
                    if type(expected) is not int or expected < 0:
                        raise ValueError(f'{name} must be a nonnegative integer')
                    if expected != actual:
                        raise VersionConflict(f'{name} does not match active pointer')
            connection.execute('INSERT INTO artifacts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                               (*identity, version + 1, digest, body['author'], payload, _now(), version or None))
            connection.execute('INSERT INTO active_pointers VALUES (?, ?, ?, ?, ?, ?) '
                               'ON CONFLICT DO UPDATE SET version=excluded.version, revision=excluded.revision',
                               (*identity, version + 1, revision + 1))
            return {'version': version + 1, 'revision': revision + 1}

        return self._tx(write)

    @staticmethod
    def _artifact(row: tuple) -> dict:
        fields = ('merchant_id', 'zone', 'kind', 'key', 'version', 'digest', 'author', 'payload', 'created_at',
                  'supersedes', 'revision')
        result = dict(zip(fields, row, strict=True))
        result['payload'] = json.loads(result['payload'])
        return result

    def get_artifact(self, mid: str, zone: str, kind: str, key: str, version: int | None = None) -> dict | None:
        if version is None:
            row = self._row('SELECT a.*, p.revision FROM artifacts a JOIN active_pointers p '
                            'USING (merchant_id, zone, kind, artifact_key, version) '
                            'WHERE a.merchant_id=? AND a.zone=? AND a.kind=? AND a.artifact_key=?',
                            (mid, zone, kind, key))
        else:
            row = self._row('SELECT *, version FROM artifacts WHERE merchant_id=? AND zone=? AND kind=? '
                            'AND artifact_key=? AND version=?', (mid, zone, kind, key, version))
        return self._artifact(row) if row else None

    def list_artifacts(self, mid: str, zone: str, kind: str, prefix: str = '', *, key: str | None = None) -> list[dict]:
        if key is not None:
            return self.artifact_history(mid, zone, kind, key)
        return [self._artifact(row) for row in self._rows(
            'SELECT a.*, p.revision FROM artifacts a JOIN active_pointers p '
            'USING (merchant_id, zone, kind, artifact_key, version) WHERE a.merchant_id=? AND a.zone=? AND a.kind=? '
            'AND substr(a.artifact_key, 1, length(?))=? ORDER BY a.artifact_key', (mid, zone, kind, prefix, prefix))]

    def artifact_history(self, mid: str, zone: str, kind: str, key: str) -> list[dict]:
        return [self._artifact(row) for row in self._rows(
            'SELECT *, version FROM artifacts WHERE merchant_id=? AND zone=? AND kind=? AND artifact_key=? '
            'ORDER BY version', (mid, zone, kind, key))]

    def append_audit(self, body: dict) -> dict:
        record = {'audit_id': uuid4().hex, **{key: _plain(body[key]) for key in
                  ('merchant_id', 'actor', 'action', 'subject_ref', 'detail')}, 'at': _now()}
        row = (*tuple(record.values())[:5], json.dumps(record['detail']), record['at'])

        def write(connection: sqlite3.Connection) -> None:
            connection.execute('INSERT INTO audit_log VALUES (?, ?, ?, ?, ?, ?, ?)', row)
            self._seal(connection, row)

        self._tx(write)
        return record

    @staticmethod
    def _digest(previous: str, row: tuple) -> str:
        return hashlib.sha256(json.dumps([previous, *row], ensure_ascii=False).encode()).hexdigest()

    @classmethod
    def _seal(cls, connection: sqlite3.Connection, row: tuple) -> None:
        seq, previous = connection.execute(
            'SELECT seq, digest FROM audit_chain ORDER BY seq DESC LIMIT 1').fetchone() or (0, '')
        connection.execute('INSERT INTO audit_chain VALUES (?, ?, ?)', (seq + 1, row[0], cls._digest(previous, row)))

    @classmethod
    def _start_audit_chain(cls, connection: sqlite3.Connection) -> None:
        """Seal the rows of a store written before the chain existed. Later gaps are never repaired."""
        if connection.execute('SELECT 1 FROM audit_chain LIMIT 1').fetchone() is None:
            for row in connection.execute('SELECT * FROM audit_log ORDER BY rowid').fetchall():
                cls._seal(connection, row)

    def verify_audit(self) -> dict:
        """Recompute every seal. `head` is worth keeping outside this file: a rewritten chain gives another head."""
        with self._lock:
            sealed = self._rows('SELECT c.seq, c.digest, l.* FROM audit_chain c LEFT JOIN audit_log l '
                                'USING (audit_id) ORDER BY c.seq')
            total = self._row('SELECT count(*) FROM audit_log')[0]
        previous = ''
        for expected, (seq, digest, *row) in enumerate(sealed, 1):
            if seq != expected or digest != self._digest(previous, tuple(row)):
                return dict(ok=False, entries=total, broken_at=expected, head=None)
            previous = digest
        return dict(ok=total == len(sealed), entries=total, broken_at=None if total == len(sealed) else len(sealed) + 1,
                    head=previous)

    def list_audit(self, mid: str, subject_ref: str | None = None) -> list[dict]:
        rows = self._rows('SELECT * FROM audit_log WHERE merchant_id=? AND (? IS NULL OR subject_ref=?) '
                          'ORDER BY rowid', (mid, subject_ref, subject_ref))
        return [dict(audit_id=aid, merchant_id=mid, actor=actor, action=action, subject_ref=ref,
                     detail=json.loads(detail), at=at) for aid, mid, actor, action, ref, detail, at in rows]

    def append_outbox(self, body: dict) -> dict:
        record = {'event_id': uuid4().hex, **{key: _plain(body[key]) for key in
                  ('event', 'merchant_id', 'subject_refs', 'attributes')}, 'committed_at': _now()}

        def write(connection):
            # Recovery may run again after an interrupted projection. The
            # financial outcome belongs to exactly one merchant, case and cut.
            release = record['attributes'].get('release_id')
            if record['event'] == 'CaseOutcomeRecorded' and release:
                for prior in self.list_outbox(record['merchant_id'], record['event']):
                    if (prior['subject_refs'] == record['subject_refs']
                            and prior['attributes'].get('release_id') == release):
                        if prior['attributes'] != record['attributes']:
                            raise VersionConflict('contradictory outcome for the same case and release')
                        return prior
            connection.execute('INSERT INTO outbox VALUES (?, ?, ?, ?, ?, ?)',
                               (record['event_id'], record['event'], record['merchant_id'],
                                json.dumps(record['subject_refs']), json.dumps(record['attributes']),
                                record['committed_at']))
            return record

        return self._tx(write)

    def list_outbox(self, mid: str, event: str | None = None) -> list[dict]:
        rows = self._rows('SELECT * FROM outbox WHERE merchant_id=? AND (? IS NULL OR event=?) '
                          'AND committed_at IS NOT NULL ORDER BY rowid', (mid, event, event))
        return [dict(event_id=eid, event=name, merchant_id=mid, subject_refs=json.loads(refs),
                     attributes=json.loads(attrs), committed_at=at) for eid, name, mid, refs, attrs, at in rows]

    def close(self) -> None:
        self._conn.close()

    def health(self) -> dict:
        self._row('SELECT 1')
        return {'status': 'ok'}

    @contextmanager
    def transaction(self):
        """Commit every write made inside the block together. Any exception rolls all of them back.

        Keep the block short: it holds the only connection. Never call a model or a provider inside it.
        """
        with self._lock:
            # Writes compose on this same connection. Only the outermost block commits.
            if self._open_transaction():
                yield self
                return
            self._execute('BEGIN IMMEDIATE')
            try:
                yield self
                self._execute('COMMIT')
            except BaseException:
                if self._open_transaction():
                    self._conn.execute('ROLLBACK')
                raise

    def _open_transaction(self) -> bool:
        try:
            return self._conn.in_transaction
        except sqlite3.Error as exc:
            raise DatabaseUnavailable(f'storage failure: {type(exc).__name__}') from exc

    def _execute(self, sql: str, args: tuple = ()):
        try:
            return self._conn.execute(sql, args)
        except sqlite3.Error as exc:
            raise DatabaseUnavailable(f'storage failure: {type(exc).__name__}') from exc

    def _tx(self, fn):
        with self.transaction():
            try:
                return fn(self._conn)
            except sqlite3.Error as exc:
                raise DatabaseUnavailable(f'storage failure: {type(exc).__name__}') from exc

    def _rows(self, sql: str, args: tuple = ()) -> list:
        # Request threads share one connection and its statement cache: an unlocked read can be reset mid-fetch.
        with self._lock:
            return self._execute(sql, args).fetchall()

    def _row(self, sql: str, args: tuple = ()):
        rows = self._rows(sql, args)
        return rows[0] if rows else None

    def active_release(self, mid: str) -> dict | None:
        """Small compare-and-swap token for the active projection and source head."""
        row = self._row(
            'SELECT a.release_id, a.revision, s.snapshot_digest, s.snapshot_version, '
            "EXISTS(SELECT 1 FROM active_pointers p WHERE p.merchant_id=a.merchant_id "
            "AND p.zone='Z1' AND p.kind IN ('refund_csv','source_bundle')) "
            'FROM active_release a LEFT JOIN source_snapshots s ON s.merchant_id=a.merchant_id '
            'WHERE a.merchant_id=? ORDER BY s.snapshot_version DESC LIMIT 1', (mid,))
        if row:
            return dict(merchant_id=mid, release_id=row[0], revision=row[1], snapshot_digest=row[2],
                        snapshot_version=row[3], has_receipts=bool(row[4]))

    def publish(self, mid: str, body: dict) -> dict:
        """Atomically activate a release, its input and view, and any new receipt."""
        source, release, view = body['snapshot'], body['release'], body['view']
        digest, rid = source['snapshot_digest'], view['release_id']
        if (any(part['payload']['merchant_id'] != mid for part in (source, release, view))
                or release['merchant_id'] != mid):
            raise PermissionError('publication outside merchant scope')
        if (release['may_activate'] is not True or release['run_mode'] != 'current'
                or rid != release['payload']['release_id'] or rid != view['payload']['release_id']
                or digest != source['payload']['snapshot_digest'] or digest != release['snapshot_digest']
                or digest != release['payload']['input_versions']['snapshot_digest']
                or digest != view['snapshot_digest']):
            raise ValueError('inconsistent publication')

        def commit(connection):
            head = self.active_release(mid)
            if body['expected'] != head:
                raise VersionConflict('source or release changed')
            if head and head['release_id'] != rid:
                pending = self.get_artifact(mid, 'Z6', 'ReceiptProjection', head['release_id'])
                if pending and pending['payload']['pending']:
                    raise VersionConflict('finish the committed receipt projection before publishing a new release')
            receipt = body.get('receipt')
            if receipt is not None:
                if not head or head['release_id'] != receipt['base_release_id']:
                    raise VersionConflict('receipt bound to another release')
                role = connection.execute('SELECT access FROM account_merchants WHERE account_id=? AND merchant_id=?',
                                          (receipt['actor'], mid)).fetchone()
                allowed = ('importer',) if receipt.get('channel_import') and 'bundle' in receipt else ('owner','accountant')
                if not role or role[0] not in allowed:
                    raise PermissionError('membership changed')
                bundle = 'bundle' in receipt
                kind = 'source_bundle' if bundle else 'refund_csv'
                sha = hashlib.sha256(receipt['bundle' if bundle else 'csv'].encode('utf-8')).hexdigest()
                if (sha != receipt['sha256'] or receipt['release_id'] != rid
                        or receipt['snapshot_version'] != head['snapshot_version'] + 1
                        or not any(a['sha256'] == sha and a['receipt_id'] == receipt['receipt_id']
                                   for a in source['payload']['artifacts'])):
                    raise ValueError('receipt does not match snapshot')
                self.put_artifact(mid, 'Z1', kind, sha, dict(
                    author='data_integration', payload=receipt, expected_version=0))
                # Persist the work item in the same transaction as the source.
                # A crash cannot leave the release visible without a retry key.
                projection = {key: receipt[key] for key in (
                    'receipt_id', 'actor', 'base_release_id', 'base_snapshot_digest', 'release_id', 'snapshot_version')}
                projection.update(pending=True, settled_orders=[] if bundle else [
                    row['order_id'] for row in receipt['changes'] if row['after']['remaining_vnd'] == 0])
                self.put_artifact(mid, 'Z6', 'ReceiptProjection', rid, dict(
                    author='resolution', payload=projection, expected_version=0))
                if bundle:
                    for mapping in receipt['mappings']:
                        self.put_artifact(mid, 'Z1', 'column_mapping', mapping['key'], dict(
                            author='data_integration', payload=mapping))
                connection.execute('INSERT INTO intake_receipts VALUES (?, ?, ?, ?)',
                                   (receipt['receipt_id'], mid, sha, receipt['received_at']))
                detail = dict(sha256=sha, base_release_id=head['release_id'], release_id=rid,
                              snapshot_digest=digest, changes=receipt['changes'])
                action = 'source_bundle_applied' if bundle else 'refund_receipt_applied'
                self.append_audit(dict(merchant_id=mid, actor=receipt['actor'], action=action,
                                       subject_ref=receipt['receipt_id'], detail=detail))
                self.append_outbox(dict(merchant_id=mid, event='DataSnapshotReady',
                                        subject_refs=[receipt['receipt_id']], attributes=detail))
                # Bind the trial versions that were actually active at the source commit.
                # A later start must not retroactively consume this notification.
                trials = {row['key']: row['version'] for row in self.list_artifacts(mid, 'Z7c', 'StrategyTrial')
                          if row['payload'].get('action') in ('start', 'continue')}
                if trials:
                    self.append_outbox(dict(merchant_id=mid, event='NewMonitoringData',
                                            subject_refs=[receipt['receipt_id']], attributes=dict(
                                                trial_versions=trials, release_id=rid, snapshot_digest=digest)))
            if head and head['has_receipts']:
                artifacts = {item['sha256'] for item in source['payload']['artifacts']}
                if any(sha not in artifacts for sha, in connection.execute(
                        "SELECT artifact_key FROM active_pointers WHERE merchant_id=? "
                        "AND zone='Z1' AND kind IN ('refund_csv','source_bundle')", (mid,))):
                    raise VersionConflict('publication drops committed receipts')
            result = self.put_snapshot(mid, source)
            if receipt is not None and (not result['created'] or result['snapshot_version'] != receipt['snapshot_version']):
                raise VersionConflict('receipt did not produce the expected snapshot')
            self.put_release(rid, release)
            self.put_view(mid, view)
            return result

        return self._tx(commit)

    # ---------------------------------------------------------------------------------------------- snapshots
    def put_snapshot(self, mid: str, body: dict) -> dict:
        snapshot_digest, semantic_digest, payload = (body[k] for k in ('snapshot_digest', 'semantic_digest', 'payload'))

        def run(c):
            head = c.execute("SELECT snapshot_version, snapshot_digest FROM source_snapshots WHERE merchant_id=? "
                             "ORDER BY snapshot_version DESC LIMIT 1", (mid,)).fetchone()
            if head and head[1] == snapshot_digest:
                return {"merchant_id": mid, "snapshot_version": head[0], "created": False}
            version = (head[0] if head else 0) + 1
            c.execute("INSERT INTO source_snapshots (merchant_id, snapshot_version, snapshot_digest, semantic_digest, "
                      "base_version, payload_json, created_at) VALUES (?,?,?,?,?,?,?)",
                      (mid, version, snapshot_digest, semantic_digest, head[0] if head else None,
                       json.dumps(payload, ensure_ascii=False, separators=(",", ":")), _now()))
            return {"merchant_id": mid, "snapshot_version": version, "created": True}
        return self._tx(run)

    def get_snapshot(self, mid: str, version: int | None = None) -> dict | None:
        row = self._row(
            "SELECT snapshot_version, snapshot_digest, semantic_digest, base_version, created_at, payload_json "
            "FROM source_snapshots WHERE merchant_id=? AND (? IS NULL OR snapshot_version=?) "
            "ORDER BY snapshot_version DESC LIMIT 1", (mid, version, version))
        if row is None:
            return None
        return {"merchant_id": mid, "snapshot_version": row[0], "snapshot_digest": row[1], "semantic_digest": row[2],
                "base_version": row[3], "created_at": row[4], "payload": json.loads(row[5])}

    # ----------------------------------------------------------------------------------------------- releases
    def put_release(self, release_id: str, body: dict) -> dict:
        payload = json.dumps(_plain(body["payload"]), ensure_ascii=False, separators=(",", ":"), sort_keys=True)

        def run(c):
            row = c.execute("SELECT payload_json FROM financial_releases WHERE release_id=?", (release_id,)).fetchone()
            if row is not None:
                if row[0] != payload:
                    raise VersionConflict(f"release {release_id} already stored with different content")
                return {"release_id": release_id, "created": False}
            c.execute("INSERT INTO financial_releases (release_id, merchant_id, run_mode, may_activate, as_of, "
                      "snapshot_digest, payload_json) VALUES (?,?,?,?,?,?,?)",
                      (release_id, body["merchant_id"], body["run_mode"], int(bool(body["may_activate"])),
                       body["as_of"], body["snapshot_digest"], payload))
            return {"release_id": release_id, "created": True}
        return self._tx(run)

    def get_release(self, release_id: str) -> dict | None:
        row = self._row("SELECT merchant_id, run_mode, may_activate, as_of, snapshot_digest, payload_json "
                        "FROM financial_releases WHERE release_id=?", (release_id,))
        if row is None:
            return None
        return {"release_id": release_id, "merchant_id": row[0], "run_mode": row[1], "may_activate": bool(row[2]),
                "as_of": row[3], "snapshot_digest": row[4], "payload": json.loads(row[5])}

    # ---------------------------------------------------------------------------------------------- accounts
    @staticmethod
    def _bump_store_access(c, mid):
        # Each owner sees only changes to their own stores, including changes by a co-owner.
        c.execute("INSERT INTO store_access_versions (owner_id, version) "
                  "SELECT account_id, 1 FROM account_merchants WHERE merchant_id=? AND access='owner' "
                  "ON CONFLICT (owner_id) DO UPDATE SET version=version+1", (mid,))

    def put_account(self, account_id: str, body: dict) -> dict:
        members = body['merchants']
        if not isinstance(members, list) or any(not isinstance(m, dict) or not isinstance(m.get('merchant_id'), str)
                                                or m.get('access') not in _ACCESS for m in members):
            raise ValueError('merchants must be a list of {merchant_id, access: owner|manager|accountant}')
        if len({m['merchant_id'] for m in members}) != len(members):
            raise ValueError('duplicate merchant_id')

        def run(c):
            before = set(c.execute("SELECT merchant_id, access FROM account_merchants WHERE account_id=?",
                                   (account_id,)))
            after = {(m['merchant_id'], m['access']) for m in body['merchants']}
            # Remove an owner's stale matrix version while that owner is still in scope.
            removed = {mid for mid, role in before - after if role == 'owner'}
            for mid in removed:
                self._bump_store_access(c, mid)
            c.execute("INSERT INTO accounts (account_id, name, email) VALUES (?,?,?) "
                      "ON CONFLICT (account_id) DO UPDATE SET name=excluded.name, email=excluded.email",
                      (account_id, body["name"], body["email"]))
            c.execute("DELETE FROM account_merchants WHERE account_id=?", (account_id,))
            c.executemany("INSERT INTO account_merchants (account_id, merchant_id, access, position) VALUES (?,?,?,?)",
                          [(account_id, m["merchant_id"], m["access"], i) for i, m in enumerate(body["merchants"])])
            for mid in {mid for mid, _ in before ^ after} - removed:
                self._bump_store_access(c, mid)
            return {"account_id": account_id}
        return self._tx(run)

    def get_account(self, account_id: str) -> dict | None:
        row = self._row("SELECT name, email FROM accounts WHERE account_id=?", (account_id,))
        if row is None:
            return None
        members = self._rows("SELECT merchant_id, access FROM account_merchants WHERE account_id=? "
                             "ORDER BY position", (account_id,))
        return {"account_id": account_id, "name": row[0], "email": row[1],
                "merchants": [{"merchant_id": m, "access": a} for m, a in members]}

    def store_access(self, owner_id: str, accountants, change: dict | None = None) -> dict:
        """Read or change a single assignment against one consistent, owner-scoped matrix."""
        def run(c):
            owner = self.get_account(owner_id)
            owned = [m['merchant_id'] for m in owner['merchants'] if m['access'] == 'owner'] if owner else []
            if not owned:
                raise PermissionError('owner required')
            row = c.execute('SELECT version FROM store_access_versions WHERE owner_id=?', (owner_id,)).fetchone()
            version = row[0] if row else 0
            people = {}
            for account_id in accountants:
                record = self.get_account(account_id)
                if not record:
                    continue
                members = [m for m in record['merchants'] if m['merchant_id'] in owned]
                if any(m['access'] != 'accountant' for m in members):
                    continue
                people[account_id] = {'name': record['name'], 'stores': {m['merchant_id'] for m in members}}

            if change is not None:
                if (set(change) != {'account_id', 'store_id', 'granted', 'expected_version'}
                        or type(change['granted']) is not bool or type(change['expected_version']) is not int
                        or change['expected_version'] < 0):
                    raise ValueError('invalid assignment')
                target, mid, grant = change['account_id'], change['store_id'], change['granted']
                if target not in people or mid not in owned:
                    raise PermissionError('assignment outside owner scope')
                if version != change['expected_version']:
                    raise VersionConflict('stale assignment version')
                assigned = people[target]['stores']
                if grant != (mid in assigned):
                    if grant:
                        c.execute("INSERT INTO account_merchants (account_id, merchant_id, access, position) "
                                  "SELECT ?, ?, 'accountant', COALESCE(MAX(position), -1)+1 "
                                  "FROM account_merchants WHERE account_id=?", (target, mid, target))
                        assigned.add(mid)
                    else:
                        c.execute("DELETE FROM account_merchants WHERE account_id=? AND merchant_id=? "
                                  "AND access='accountant'", (target, mid))
                        assigned.remove(mid)
                    self._bump_store_access(c, mid)
                    version += 1
                    self.append_audit({'merchant_id': mid, 'actor': owner_id, 'subject_ref': target,
                                       'action': 'store_access_granted' if grant else 'store_access_revoked',
                                       'detail': {'access': 'accountant', 'version': version}})
            return {'version': version, 'store_ids': owned,
                    'accountants': [{'account_id': key, 'name': person['name'],
                                     'store_ids': [mid for mid in owned if mid in person['stores']]}
                                    for key, person in people.items()]}
        return self._tx(run)

    # ---------------------------------------------------------------------------------------------- contacts
    def put_contact(self, mid: str, body: dict) -> dict:
        def run(c):
            c.execute("INSERT INTO merchant_contacts (merchant_id, contact_email, address, updated_at) VALUES (?,?,?,?) "
                      "ON CONFLICT (merchant_id) DO UPDATE SET contact_email=excluded.contact_email, "
                      "address=excluded.address, updated_at=excluded.updated_at",
                      (mid, body["contact_email"], body["address"], _now()))
            return {"merchant_id": mid}
        return self._tx(run)

    def get_contact(self, mid: str) -> dict | None:
        row = self._row("SELECT contact_email, address, updated_at FROM merchant_contacts WHERE merchant_id=?", (mid,))
        if row is None:
            return None
        return {"merchant_id": mid, "contact_email": row[0], "address": row[1], "updated_at": row[2]}

    # ------------------------------------------------------------------------------------------------- views
    def put_view(self, mid: str, body: dict) -> dict:
        payload = json.dumps(body["payload"], ensure_ascii=False, separators=(",", ":"))

        def run(c):
            created = c.execute(
                "INSERT INTO ui_views (merchant_id, release_id, snapshot_digest, engine_version, payload_json, created_at) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT (merchant_id, release_id) DO UPDATE SET payload_json=excluded.payload_json",
                (mid, body["release_id"], body["snapshot_digest"], body["engine_version"], payload, _now())).rowcount
            rev = c.execute("SELECT revision FROM active_release WHERE merchant_id=?", (mid,)).fetchone()
            c.execute("INSERT INTO active_release (merchant_id, release_id, revision) VALUES (?,?,?) "
                      "ON CONFLICT (merchant_id) DO UPDATE SET release_id=excluded.release_id, revision=excluded.revision",
                      (mid, body["release_id"], (rev[0] if rev else 0) + 1))
            return {"merchant_id": mid, "release_id": body["release_id"], "created": bool(created)}
        return self._tx(run)

    def get_view(self, mid: str) -> dict | None:
        row = self._row(
            "SELECT v.release_id, v.snapshot_digest, v.engine_version, v.created_at, v.payload_json FROM ui_views v "
            "JOIN active_release a ON a.merchant_id=v.merchant_id AND a.release_id=v.release_id WHERE v.merchant_id=?",
            (mid,))
        if row is None:
            return None
        return {"merchant_id": mid, "release_id": row[0], "snapshot_digest": row[1], "engine_version": row[2],
                "created_at": row[3], "payload": json.loads(row[4])}

    def list_views(self) -> list[dict]:
        rows = self._rows(
            "SELECT v.merchant_id, v.release_id, v.snapshot_digest, v.engine_version, v.created_at, "
            "json_extract(m.payload_json, '$.pending') FROM ui_views v "
            "JOIN active_release a ON a.merchant_id=v.merchant_id AND a.release_id=v.release_id "
            "LEFT JOIN active_pointers p ON p.merchant_id=v.merchant_id AND p.zone='Z6' "
            "AND p.kind='ReceiptProjection' AND p.artifact_key=v.release_id "
            "LEFT JOIN artifacts m ON m.merchant_id=p.merchant_id AND m.zone=p.zone AND m.kind=p.kind "
            "AND m.artifact_key=p.artifact_key AND m.version=p.version ORDER BY v.merchant_id")
        return [{"merchant_id": r[0], "release_id": r[1], "snapshot_digest": r[2], "engine_version": r[3],
                 "created_at": r[4], "projection_pending": bool(r[5])} for r in rows]
