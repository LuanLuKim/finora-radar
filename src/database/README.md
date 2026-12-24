# Finora database library

`database.store.Store` is an embedded SQLite store. The application process (`backend.api.server`) opens the file in-process; there is no database server, port or token, and nothing else reads or writes the file while the application runs.

```python
from database.store import DEFAULT_PATH, Store

store = Store(os.environ.get('FINORA_DB_PATH') or DEFAULT_PATH)   # default: var/finora.sqlite
```

The file and its folder are created on first use. `":memory:"` gives a throwaway store for tests.

| File | Responsibility |
|---|---|
| `schema.sql` | Tables, applied on every open (`CREATE ... IF NOT EXISTS`). Source and releases: `source_snapshots`, `intake_receipts`, `evidence_refs`, `financial_releases`, `active_release`, `ui_views`. Case work: `artifacts`, `active_pointers`, `audit_log`, `audit_chain` (one SHA-256 seal per audit row, checked by `Store.verify_audit()`), `outbox`. Identity: `accounts`, `account_merchants`, `store_access_versions`, `merchant_contacts`. |
| `store.py` | All reads and writes, transactions, version checks, and the one in-place migration (the `accountant` role). |

Payloads are opaque JSON: the store versions and serves them, and holds no financial rules. The application uses one `Store`, shared by its request and worker threads through one connection and one lock.

## Transactions

Every write method is atomic by itself. To commit several together (case change, audit row, event), wrap them:

```python
with zones.transaction(merchant_id):   # backend.shared_state.zones.ZoneStore: merchant lock, then store.transaction()
    zones.put(...)
    zones.audit(...)
    zones.emit(...)
```

- The block opens with `BEGIN IMMEDIATE`. Any exception rolls all of it back. A process killed inside it leaves nothing behind.
- Blocks nest; only the outermost one commits.
- The block holds the only connection, so other threads wait, readers included. Keep it short and never call a model or a provider inside it.
- Lock order: the API lock, then the merchant lock, then the store lock.

A SQLite failure is raised as `DatabaseUnavailable` (the API answers 503).

## Version conflicts

Artifacts are append-only. `put_artifact` adds version N+1 and moves the active pointer in the same transaction. A writer states what it read, and a mismatch raises `VersionConflict` (the API answers 409) without writing:

| Check | Meaning |
|---|---|
| `expected_version`, `expected_revision` | The key being written is still at this value. `0` means it must not exist yet. |
| `active_guard` | Another artifact of the same merchant is still at the given version. |
| `expected_release_id` | This financial release is still the merchant's active one. |

The same idea applies elsewhere: `publish` compares the whole active head (`active_release`) with the caller's `expected`, a release ID can never be stored twice with different content, and `store_access` takes the assignment version the owner saw.

## Release binding

Outputs computed from one financial release must not land after new evidence replaces it. For zones `Z4a`, `Z5`, `Z7a` and `Z7b`, a payload carrying `release_id` is pinned to it even without `expected_release_id`; the check runs inside the insert's transaction.

`publish` activates a release, its snapshot, its screen view and any new receipt together, or nothing. It refuses to replace a release whose receipt projection is still pending, or to drop committed receipts.

## Merchant scope

Records are keyed by `merchant_id` and reads ask for it. A write is rejected with `PermissionError` when the author does not own the zone, when the payload names another merchant anywhere inside it, or when a publication mixes merchants. `get_release` is looked up by release ID and `list_views` spans merchants, so their callers filter. The store does not authenticate users: account permissions are enforced by the application.

## Backup and restore

The file runs in WAL mode, so copying `finora.sqlite` alone while the application runs can miss committed data. Use SQLite's backup API, which is safe while the application runs:

```sh
python -c "import sqlite3; src = sqlite3.connect('var/finora.sqlite'); dst = sqlite3.connect('var/finora-backup.sqlite'); src.backup(dst); dst.close(); src.close()"
```

To restore, stop the application, delete `finora.sqlite-wal` and `finora.sqlite-shm` if present, and put the backup in place of `finora.sqlite`.

## Why SQLite, and when to move

The MVP runs one application process on one machine. SQLite gives it atomic transactions and a single file to back up, with no server to install, secure or keep running, and no partial failure between the application and its data.

Move to PostgreSQL when more than one application process is needed (more load, rolling restarts, several hosts). SQLite allows one writer at a time, and a second process would wait and then fail with `DatabaseUnavailable`; the merchant locks, cached releases and preparation progress also live in one process's memory. That move needs database-level locking in place of those locks, not only a new store class. Do not share the file over a network drive.
