"""Finora application: HTTP JSON API for the frontend, all modules and the embedded database in one process.

Run:  python -B -m backend.api.server
Env:  FINORA_API_PORT=8000  FINORA_DB_PATH=var/finora.sqlite  FINORA_DATASET=<package dir>
      FINORA_AS_OF=2026-12-02T23:59:59+07:00  FINORA_REFRESH=1 (recompute on start even if views are current)
      FINORA_FEATURED=<comma-separated merchant ids listed first in the picker>
      FINORA_ACCOUNT_STORES=<id:owner,id:manager,…> stores of the demo account (seeded once)
      FINORA_MONITOR_SECONDS=300 (interval of the case scheduler; 0 turns it off)
"""
from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from backend.cli import DEFAULT_AS_OF
from backend.governance.authz import require
from backend.governance.approval import DuplicateSigner
from backend.governance.decision_review import ReviewBlocked
from backend.governance.evidence import ConfirmationRequired
from backend.governance.identity import PRINCIPAL_HEADER, Principal, resolve_principal
from backend.presentation.view_model import SCHEMA, merchant_order
from backend.presentation.order_status import order_facts, search_terms
from backend.presentation.evidence import source_summary
from backend.orchestrator.service import Orchestrator
from backend.shared_state.errors import DatabaseUnavailable, VersionConflict
from backend.shared_state.locking import merchant_lock
from backend.financial_intelligence.context import EvaluationContext
from backend.policy_catalog import build_policy
from database.store import DEFAULT_PATH, Store

from . import session
from .account import ACCOUNT_ID, DEMO_PROFILES, DEMO_STORES, clean_contact, parse_stores
from .pipeline import (DEFAULT_DATASET, ENGINE_VERSION, committed_snapshot, evaluate_snapshot, publication_body,
                       run_pipeline)
from .receipts import _project, restore_imports
from .routes import HttpError, load_routes

ORDER_FIELDS = ("id", "date", "time", "summary", "method", "payable", "moneyState", "booksState", "primaryCode",
                "received", "caseId")
MAX_PAGE_SIZE = 200
MAX_BODY = 64 * 1024


class FinoraApi:
    """Application service behind the HTTP handler; usable in-process by tests."""

    def __init__(self, db: Store, dataset: str | Path = DEFAULT_DATASET, as_of: str = DEFAULT_AS_OF,
                 featured: tuple[str, ...] = (), account_stores: tuple[tuple[str, str], ...] = (), *,
                 llm=None, demo: bool = False, background: bool = False) -> None:
        self.db = db
        self.account_stores = tuple(account_stores)
        self.featured = tuple(featured)
        self.dataset = Path(dataset)
        self.as_of = datetime.fromisoformat(as_of)
        self._lock = threading.RLock()
        self._identity_lock = threading.Lock()
        self._identity_seeded = False
        self._index: dict[str, dict] = {}
        self._releases = {}
        self._order_facts = {}
        self.demo = demo
        self.background = background
        self.workflow = Orchestrator(db, self.dataset, llm, demo=demo)
        self._workers = ThreadPoolExecutor(2, thread_name_prefix='demo') if demo and background else None
        self.last_run: dict = {}
        self.monitor = None   # Set when the process starts the case scheduler.

    # ------------------------------------------------------------------------------------------- lifecycle
    def sync(self, force: bool = False) -> dict:
        """Use the views in the database when they are current for this engine, otherwise recompute them."""
        with self._lock:
            views = self.db.list_views()
            current = views and all(v["engine_version"] == ENGINE_VERSION for v in views)
            if self._workers and current:
                # A crash between the first and last publication must not make
                # the next boot accept a partial catalogue as a complete one.
                current = not self.workflow.seed_pending(self.principal(ACCOUNT_ID).roles)
            if force or not current:
                return self._refresh_locked(first_boot=not views and bool(self._workers))
            index = {}
            for v in views:
                payload = self.db.get_view(v["merchant_id"])["payload"]
                if "profile" not in payload["store"]:      # stored before the profile screen existed
                    return self._refresh_locked()
                index[v["merchant_id"]] = self._entry(payload)
            self._releases = {mid: entry for mid, entry in self._releases.items()
                              if mid in index and entry.release.release_id == index[mid]['releaseId']}
            self._index = index
            for view in views:
                if view.get('projection_pending'):
                    mid = view['merchant_id']
                    with merchant_lock(mid):
                        _project(self, mid, *self.binding(mid))
            if self._workers:
                for mid in self._demo_order():
                    marker = self.workflow.store.get('Z10', 'demo_preparation', mid, 'current') or {}
                    if marker.get('release_id') != index[mid]['releaseId'] or marker.get('pending'):
                        self.binding(mid)
                        self._enqueue(self._releases[mid])
            self.last_run = {"mode": "loaded", "merchants": len(self._index)}
            return self.last_run

    def refresh(self) -> dict:
        with self._lock:
            return self._refresh_locked()

    def _refresh_locked(self, *, first_boot=False) -> dict:
        if not self.dataset.exists():
            raise HttpError(503, f"dataset not found: {self.dataset}")
        run = run_pipeline(self.dataset, self.as_of)
        created = 0
        index = {}
        entries = {}
        deferred = []
        priority = self.principal(ACCOUNT_ID).roles if first_boot else {}
        if first_boot:
            self.workflow.mark_seed(priority, True)
        for r in run.results:
            if first_boot and priority and r.merchant_id not in priority:
                deferred.append(r)
                continue
            head = self.db.active_release(r.merchant_id)
            if head and head['has_receipts']:
                r = restore_imports(self.db, r, head)
            with merchant_lock(r.merchant_id):
                published = self.db.publish(r.merchant_id, publication_body(r, head))
            created += bool(published['created'])
            index[r.merchant_id] = self._entry(r.view)
            entries[r.merchant_id] = r
            if head and head.get('has_receipts'):
                with merchant_lock(r.merchant_id):
                    _project(self, r.merchant_id, r.context, r.release)
        self._releases = entries
        self._index = index
        if self.demo:
            for mid in self._demo_order():
                if self._workers:
                    self._enqueue(entries[mid])
                else:
                    self.workflow.publish(entries[mid])
        self.last_run = {"mode": "computed", "merchants": len(index), "new_snapshots": created,
                         "integrity_failures": sorted(run.failures)}
        if deferred:
            self.last_run['catalogue_pending'] = True
            threading.Thread(target=self._complete_catalogue, args=(deferred, index, priority),
                             name='demo-catalogue', daemon=True).start()
        elif self._workers:
            self.workflow.mark_seed(self.principal(ACCOUNT_ID).roles, False)
        return self.last_run

    def _complete_catalogue(self, deferred, index, priority):
        # Only used on an empty demo DB. A refresh or an import wins any race.
        try:
            for entry in deferred:
                mid = entry.merchant_id
                body = publication_body(entry, None)
                with merchant_lock(mid):
                    result = self.db.publish(mid, body)
                with self._lock:
                    if self._index is not index:
                        return
                    self._releases[mid] = entry
                    index[mid] = self._entry(entry.view)
                    self.last_run = dict(self.last_run, merchants=len(index),
                                         new_snapshots=self.last_run['new_snapshots'] + bool(result['created']))
            self.workflow.mark_seed(priority, False)
            with self._lock:
                if self._index is index:
                    self.last_run = dict(self.last_run, catalogue_pending=False)
        except Exception as exc:
            print(f'[backend] catalogue incomplete: {type(exc).__name__}', file=sys.stderr)

    def _demo_order(self):
        return merchant_order(self.principal(ACCOUNT_ID).roles.keys() & self._index.keys(), self.featured)

    def _enqueue(self, entry):
        progress = self.workflow.progress
        if not progress.queue(entry.release):
            return

        def prepare():
            try:
                self.workflow.mark_preparation(entry.release, True)
                self.workflow.publish(entry)
                self.workflow.mark_preparation(entry.release, False)
            except Exception as exc:
                progress.finish(entry.release, failed=True)
                print(f'[backend] demo preparation stopped: {type(exc).__name__}', file=sys.stderr)
            else:
                progress.finish(entry.release)

        self._workers.submit(prepare)

    def binding(self, mid: str):
        self._ready()
        with self._lock:
            entry = self._releases.get(mid)
            if entry is None:
                if mid not in self._index:
                    raise HttpError(404, 'resource_not_found')
                expected = self._index[mid]['releaseId']
                source, committed = self.db.get_snapshot(mid), self.db.get_release(expected)
                if not source or not committed or committed['payload']['input_versions']['snapshot_digest'] != source['snapshot_digest']:
                    raise HttpError(409, 'stale_version')
                snapshot = committed_snapshot(source['payload'])
                cutoff = datetime.fromisoformat(committed['payload']['as_of'])
                entry = evaluate_snapshot(EvaluationContext(snapshot, build_policy(snapshot), cutoff))
                if entry.release.release_id != expected:
                    raise HttpError(409, 'stale_version')
                self._releases[mid] = entry
            return entry.context, entry.release

    @staticmethod
    def _entry(view: dict) -> dict:
        s = view["store"]
        return {"id": view["merchant_id"], "name": s["name"], "location": s["location"], "releaseId": view["release_id"]}

    def _ready(self) -> None:
        if not self._index:
            self.sync()

    # ---------------------------------------------------------------------------------------------- reads
    def health(self) -> dict:
        try:
            db = self.db.health()["status"]
        except DatabaseUnavailable:
            db = "unavailable"
        return {"status": "ok" if db == "ok" else "degraded", "service": "backend", "database": db,
                "engine_version": ENGINE_VERSION, "merchants": len(self._index), "last_run": self.last_run,
                "monitoring": self.monitor.schedule() if self.monitor else {"enabled": False}}

    def monitoring(self, mid: str) -> dict:
        return self.monitor.status(mid) if self.monitor else {"enabled": False}

    def merchants(self, principal: Principal) -> dict:
        self._ready()
        return {"merchants": [self._index[m] for m in merchant_order(self._index.keys() & principal.roles.keys(), self.featured)]}

    def _view(self, mid: str) -> dict:
        self._ready()
        if mid not in self._index:
            raise HttpError(404, f"unknown merchant {mid}")
        if mid in self._releases:
            return self._releases[mid].view
        got = self.db.get_view(mid)
        if got is None:
            raise HttpError(404, f"no view stored for {mid}")
        return got["payload"]

    def _order_view(self, mid):
        with self._lock:
            ctx, release = self.binding(mid)
            view = self._view(mid)
            cached = self._order_facts.get(mid)
            if cached is None or cached[0] is not release:
                cached = self._order_facts[mid] = (release, order_facts(ctx, release, view['cases']),
                                                   source_summary(ctx, release))
            return view, cached[1], cached[2]

    def view(self, mid: str, principal: Principal) -> dict:
        """Frontend bundle (schema finora-ui/2) holding one merchant; orders are served by ``orders``."""
        self._access(mid, principal)
        v, facts, sources = self._order_view(mid)
        store = {k: val for k, val in v["store"].items() if k not in ("orders", "profile")}
        store["orderFacts"] = facts
        store["sourceSummary"] = sources
        store["orderCount"] = len(v["store"].get("orders", ()))
        return {"schema": SCHEMA, "as_of": v["as_of"], "engine_version": v["engine_version"],
                "source": "backend API · database view", "merchants": merchant_order(self._index.keys() & principal.roles.keys(), self.featured),
                "directory": self.account(principal)["stores"], "releases": {mid: v["release_id"]},
                "stores": {mid: store}, "cases": v["cases"], "flows": v["flows"], "bills": v["bills"]}

    # ------------------------------------------------------------------------------------- account and profile
    def seed_identities(self) -> None:
        if self._identity_seeded:   # Signing resolves accounts inside a transaction: take no lock once seeded.
            return
        with self._identity_lock:
            if self._identity_seeded:
                return
            owner = self.db.get_account(ACCOUNT_ID)
            stores = ([(item['merchant_id'], item['access']) for item in owner['merchants']]
                      if owner is not None else self.account_stores or DEMO_STORES)
            for account_id, profile in DEMO_PROFILES.items():
                if (owner if account_id == ACCOUNT_ID else self.db.get_account(account_id)) is None:
                    assigned = stores
                    if self.demo and account_id != ACCOUNT_ID:
                        # The second signer starts with only the stores used in the demo cases.
                        assigned = [(mid, role) for mid, role in stores if role == 'owner'
                                    and (account_id != 'ACC-KHOA' or mid in self.workflow.cases)]
                    self.db.put_account(account_id, {**profile, 'merchants': [
                        {'merchant_id': mid, 'access': access if account_id == ACCOUNT_ID else 'accountant'}
                        for mid, access in assigned]})
            self._identity_seeded = True

    def principal(self, account_id: str) -> Principal:
        self.seed_identities()
        return resolve_principal(self.db, account_id)

    @staticmethod
    def _principal_view(principal: Principal) -> dict:
        role = next((role for role in ('owner', 'accountant', 'manager') if role in principal.roles.values()), None)
        return {**principal.to_dict(), 'role': role}

    def account(self, principal: Principal) -> dict:
        self._ready()
        record = self.db.get_account(principal.account_id)
        stores = [{**self._index[mid], 'access': role} for mid, role in principal.roles.items() if mid in self._index]
        identity = self._principal_view(principal)
        return {"account": {"id": record["account_id"], "name": record["name"], "email": record["email"]},
                "stores": stores, 'role': identity['role'], 'principal': identity}

    def _access(self, mid: str, principal: Principal) -> str:
        role = require(principal, mid, 'read')
        self._ready()
        if mid not in self._index:
            raise HttpError(404, 'resource_not_found')
        return role

    def profile(self, mid: str, principal: Principal) -> dict:
        access = self._access(mid, principal)
        profile = dict(self._view(mid)["store"]["profile"])
        contact = self.db.get_contact(mid)
        if contact:
            profile.update(contactEmail=contact["contact_email"], address=contact["address"])
        return {"merchant_id": mid, "access": access, "profile": profile,
                "contactUpdatedAt": contact["updated_at"] if contact else None}

    def update_contact(self, mid: str, body: dict, principal: Principal) -> dict:
        self._access(mid, principal)
        require(principal, mid, 'set_context')
        try:
            contact = clean_contact(body)
        except ValueError as exc:
            raise HttpError(400, str(exc)) from exc
        self.db.put_contact(mid, {"contact_email": contact["contactEmail"], "address": contact["address"]})
        return self.profile(mid, principal)

    def orders(self, mid: str, q: str = "", state: str = "", page: int = 1, size: int = 20, *,
               principal: Principal, channel: str = '', cause: str = '', ledger: bool = False, sort: str = '') -> dict:
        self._access(mid, principal)
        view, facts, _ = self._order_view(mid)
        rows = [dict(zip(ORDER_FIELDS, r)) for r in view["store"].get("orders", ())]
        if channel or cause:
            _, release = self.binding(mid)
            if view['release_id'] != release.release_id:
                raise HttpError(409, 'stale_version')
            findings = {f.scope_id for f in release.findings if f.scope_type == 'order' and
                        f.merchant_id == mid and f.code == cause and f.is_exception}
            selected = {o.order_id for o in release.orders if o.merchant_id == mid
                        and (not channel or o.channel_code == channel)
                        and (not cause or o.order_id in findings or o.primary_code == cause)}
            rows = [r for r in rows if r['id'] in selected]
        needle = q.strip().casefold()
        if needle:
            rows = [r for r in rows if any(needle in str(value).casefold() for value in (
                r['id'], r['summary'], r['method'], r['primaryCode'], *search_terms(facts.get(r['id'], {}))) if value)]
        if state == "case":
            rows = [r for r in rows if r["caseId"]]
        elif state == 'books':
            rows = [r for r in rows if r['booksState'] == 'mismatch' or facts.get(r['id'], {}).get('book_issues')]
        elif state in ('credited', 'cash', 'bank', 'refund_credited'):
            credited = {r[0] for r in view["store"]["receivedRows"]}
            rows = [r for r in rows if r['id'] in credited]
            if state == 'refund_credited':
                rows = [r for r in rows if facts[r['id']]['refund_due_vnd']]
            elif state != 'credited':
                rows = [r for r in rows if (facts[r['id']]['method_code'] == 'CASH') == (state == 'cash')]
        elif state:
            rows = [r for r in rows if r["moneyState"] == state]
        if ledger and sort:
            field = {'expected': 'expected_net_vnd', 'received': 'received_vnd',
                     'books': 'books_gap_vnd'}.get(sort)
            if not field:
                raise HttpError(400, 'invalid order sort')
            def rank(row):
                n = facts.get(row['id'], {}).get(field)
                return (n is None, -(abs(n) if field == 'books' else n) if n is not None else 0, row['id'])
            rows.sort(key=rank)
        size = max(1, min(size, MAX_PAGE_SIZE))
        pages = max(1, -(-len(rows) // size))
        page = max(1, min(page, pages))
        shown = rows[(page - 1) * size: page * size]
        for row in shown:
            info = facts.get(row['id'], {})
            row['contractual_net_vnd'] = info.get('expected_net_vnd')
            row['expected_payout_date'] = info.get('due_date')
            row['received'] = info.get('received_vnd')
            row['method'] = info.get('method') or row['method']
            if ledger:
                for field in ('channel', 'verification', 'net_assumption', 'amount_at_stake_vnd',
                              'refund_due_vnd', 'books_gap_vnd'):
                    row[field] = info.get(field)
        return {"merchant_id": mid, "release_id": view.get('release_id'), "total": len(rows), "page": page, "pages": pages, "size": size,
                "rows": shown}


    def refresh_for(self, principal: Principal) -> dict:
        if not principal.explicit or principal.account_id != ACCOUNT_ID or 'owner' not in principal.roles.values():
            raise PermissionError('only the demo owner can refresh shared views')
        result = self.refresh()
        return dict(result, merchants=len(self._index.keys() & principal.roles.keys()),
                    integrity_failures=[m for m in result['integrity_failures'] if m in principal.roles],
                    new_snapshots=None)


def make_handler(api: FinoraApi, quiet: bool = False):
    routes = load_routes(api)

    class Handler(BaseHTTPRequestHandler):
        server_version = "FinoraAPI/1"

        def log_message(self, fmt, *args):  # noqa: N802 - stdlib name
            if not quiet:
                sys.stderr.write(f'[backend] {self.command} request completed\n')

        def _send(self, status: int, body: dict, cookie=None) -> None:
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            if cookie:
                self.send_header("Set-Cookie", cookie)
            if status == 204:
                self.end_headers()
                return
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass   # client went away; nothing to answer

        def _json_body(self) -> dict:
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError as exc:
                raise HttpError(400, "invalid Content-Length") from exc
            path = urlsplit(self.path).path
            maximum = MAX_BODY
            if path.endswith(('/policy/extract', '/policy/sources')) or (
                    '/policy/sources/' in path and path.endswith(('/corrections','/draft','/review'))):
                maximum = 3 * 1024 * 1024
            elif '/assurance/mei/cases/' in path and path.endswith(('/sources', '/receipts')):
                maximum = 7 * 1024 * 1024          # one table of 2 MB or one photo of 5 MB, as base64
            elif '/source-import/' in path:
                maximum = 8 * 1024 * 1024
            if not 0 <= size <= maximum:
                raise HttpError(413, "body too large")
            if not size and self.command != 'PUT':
                return {}
            # JSON only: a cross-origin form cannot send this type without a preflight this server never grants.
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                raise HttpError(415, "Content-Type must be application/json")
            raw = self.rfile.read(size)
            try:
                body = json.loads(raw or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise HttpError(400, "invalid JSON") from exc
            if not isinstance(body, dict):
                raise HttpError(400, "body must be a JSON object")
            return body

        def _dispatch(self, method: str) -> None:
            url = urlsplit(self.path)
            try:
                if url.path == '/api/session/accounts' and method == 'GET':
                    return self._send(200, session.accounts())
                if url.path == '/api/session' and method == 'POST':
                    account_id = self._json_body().get('account_id')
                    if not isinstance(account_id, str) or account_id not in DEMO_PROFILES:
                        raise PermissionError('unknown demo account')
                    identity = api._principal_view(api.principal(account_id))
                    return self._send(200, {'principal': identity}, session.cookie(account_id))
                if url.path == '/api/session' and method == 'DELETE':
                    return self._send(204, {}, session.cookie())
                header = self.headers.get(PRINCIPAL_HEADER) if os.getenv('FINORA_ALLOW_PRINCIPAL_HEADER') == '1' else None
                actor = header if header is not None else session.read_cookie(self.headers.get('Cookie', ''))
                if not actor:
                    raise HttpError(401, 'unauthenticated')
                try:
                    principal = api.principal(actor)
                    if 'importer' in principal.roles.values():
                        raise PermissionError('channel identity not allowed over HTTP')
                except PermissionError as exc:
                    raise HttpError(401, 'unauthenticated') from exc
                if url.path == '/api/session' and method == 'GET':
                    return self._send(200, {'principal': api._principal_view(principal)})
                known = False
                for verb, pattern, fn in routes:
                    m = pattern.fullmatch(url.path)
                    if m:
                        known = True
                        if verb == method:
                            if url.path.startswith('/api/merchants/') and m.groups():
                                require(principal, unquote(m.group(1)), 'read')
                            body = self._json_body() if method in ('PUT', 'POST', 'PATCH', 'DELETE') else {}
                            # Slow operations own their release/version checks. Never hold
                            # the shared index lock while waiting for a provider.
                            independent = getattr(fn, 'snapshot_read', False) or getattr(fn, 'model_work', False)
                            with nullcontext() if independent else api._lock:
                                result = fn(tuple(unquote(part) for part in m.groups()), parse_qs(url.query), body, principal)
                            return self._send(200, result)
                raise HttpError(405 if known else 404, "method not allowed" if known else "not found")
            except HttpError as exc:
                # A close with an unread POST can reset the connection on Windows
                # before the client receives the 401. Never parse unauthenticated data.
                if exc.status == 401 and method in ('PUT', 'POST', 'PATCH', 'DELETE'):
                    try:
                        length = int(self.headers.get('Content-Length', '0'))
                        if 0 < length <= MAX_BODY and not self.headers.get('Expect'):
                            self.connection.settimeout(1.0)
                            self.rfile.read(length)
                    except (ValueError, OSError):
                        pass
                code = {400: 'invalid_input', 409: 'stale_version', 503: 'unavailable'}.get(exc.status, str(exc))
                self._send(exc.status, exc.public or {"error": code})
            except DuplicateSigner:
                self._send(403, {'error': 'duplicate_signer'})
            except PermissionError:
                self._send(403, {'error': 'forbidden'})
            except ReviewBlocked:
                self._send(409, {'error': 'review_blocked'})
            except ConfirmationRequired as exc:
                self._send(409, {'error': 'confirmation_required', 'message': str(exc)})
            except VersionConflict:
                self._send(409, {'error': 'stale_version'})
            except DatabaseUnavailable:
                self._send(503, {"error": "unavailable"})
            except Exception as exc:  # pragma: no cover - last-resort guard, keeps the service up
                if not quiet:
                    frame = traceback.extract_tb(exc.__traceback__)[-1]
                    sys.stderr.write(f'[backend] {type(exc).__name__} in {Path(frame.filename).name}:{frame.lineno}\n')
                self._send(500, {"error": "internal_error"})

        def do_GET(self):  # noqa: N802
            self._dispatch("GET")

        def do_PUT(self):  # noqa: N802
            self._dispatch("PUT")

        def do_POST(self):  # noqa: N802
            self._dispatch("POST")

        def do_PATCH(self):
            self._dispatch('PATCH')

        def do_DELETE(self):
            self._dispatch('DELETE')

    return Handler


class _Server(ThreadingHTTPServer):
    request_queue_size = 128  # The default of 5 refuses connections when many people open Finora at once.


def serve(api: FinoraApi, port: int, host: str = "127.0.0.1", quiet: bool = False) -> ThreadingHTTPServer:
    return _Server((host, port), make_handler(api, quiet))


def main() -> None:
    if os.environ.get('FINORA_VNPT') == '1' and not os.environ.get('FINORA_DATASET'):
        raise SystemExit('[backend] FINORA_VNPT=1 needs FINORA_DATASET. See docs/vnpt/DEMO.md')
    database = Store(os.environ.get('FINORA_DB_PATH') or DEFAULT_PATH)
    api = FinoraApi(database, os.environ.get("FINORA_DATASET", str(DEFAULT_DATASET)), os.environ.get("FINORA_AS_OF", DEFAULT_AS_OF),
                    tuple(m for m in os.environ.get("FINORA_FEATURED", "").split(",") if m),
                    account_stores=parse_stores(os.environ.get("FINORA_ACCOUNT_STORES", "")),
                    demo=os.environ.get('FINORA_DEMO') == '1', background=True)
    try:   # sync before binding the port, so "listening" means ready to answer
        api.seed_identities()
        print(f"[backend] sync: {api.sync(force=os.environ.get('FINORA_REFRESH') == '1')}", flush=True)
    except (DatabaseUnavailable, HttpError) as exc:
        print(f"[backend] sync deferred: {exc}", flush=True)
    httpd = serve(api, int(os.environ.get("FINORA_API_PORT", "8000")))
    print(f"[backend] listening on http://127.0.0.1:{httpd.server_address[1]}", flush=True)
    from . import case_monitor, policy_monitor, reconciliation_cycle
    stop_monitors = [case_monitor.start_monitor(api), policy_monitor.start_monitor(api), *reconciliation_cycle.start(api)]
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for stop in stop_monitors:
            stop()
        httpd.server_close()
        if api._workers:
            api._workers.shutdown(wait=False, cancel_futures=True)
        database.close()


if __name__ == "__main__":
    main()
