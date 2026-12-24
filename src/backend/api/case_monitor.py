"""Scheduled rechecks on committed, source-checked evidence.

The business clock is ``api.as_of``, never the wall clock. The scheduler moves cases through the normal
Core and lifecycle rules and finishes interrupted deliveries. It never calls a model, signs, proposes or
hands off.
"""
from __future__ import annotations

import logging
import os
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from math import isfinite
from threading import TIMEOUT_MAX

from backend.financial_intelligence.context import assess_capabilities
from backend.governance.audit import record_audit
from backend.governance.identity import Principal
from backend.resolution.lifecycle import CASE_KIND
from backend.resolution.queries import MONITORING
from backend.shared_state.errors import DatabaseUnavailable, VersionConflict
from backend.shared_state.locking import merchant_lock

from .background import run_every
from .pipeline import evaluate_snapshot, publication_body
from .receipts import _project

SYSTEM = 'SYSTEM-CASE-MONITOR'
DEFAULT_SECONDS = 300
FIRST_DELAY = 5
MAX_ATTEMPTS = 5
WAITING = MONITORING | {'watching', 'no_action'}
_LOG = logging.getLogger(__name__)


def evidence_cut(ctx, release, clock):
    """Latest cut up to ``clock`` at which the stored evidence still supports every current conclusion.

    Without a statement for the due day, a missing credit proves nothing: the recheck has to wait for it.
    """
    needed = {name for name, item in release.capabilities.items() if item['available']} | {'payout_absence'}
    ends = {cov.usable_window.end for cov in ctx.snapshot.coverage.values() if cov.usable_window}
    for day in sorted(ends | {clock.date()}, reverse=True):
        if ctx.as_of_date < day <= clock.date():
            capabilities = assess_capabilities(ctx.snapshot, day)
            if all(capabilities[name].available for name in needed):
                return min(clock, datetime.combine(day, time(23, 59, 59), clock.tzinfo))
    return None


class CaseMonitor:
    def __init__(self, api, seconds=DEFAULT_SECONDS):
        self.api, self.seconds = api, seconds
        self.last_tick = self.next_tick = None
        self._ticks = 0
        self._transit = {}    # merchant -> (release id, cut day, recheck day of each in-transit order)
        self._failures = {}   # merchant -> {(kind, reference): failure}
        self._counts = {}     # merchant -> transitions made since the process started
        self._status = {}     # merchant -> last published status, replaced whole for concurrent readers

    def tick(self, stop=None):
        self._ticks += 1
        with self.api._lock:
            merchants = list(self.api._index)
        for mid in merchants:
            if stop and stop.is_set():
                return
            self._counts.setdefault(mid, dict(closed=0, reopened=0, rescheduled=0))
            # Reading a merchant can fail for a while. Keep trying, more slowly, and leave the others alone.
            self._try(mid, 'merchant', mid, lambda: self._merchant(mid, stop), bounded=False)
            self._status[mid] = dict(self._status.get(mid, {}), counts=dict(self._counts[mid]),
                                     failures=self._failed(mid))
        self.last_tick = datetime.now(timezone.utc)
        self.next_tick = self.last_tick + timedelta(seconds=self.seconds)

    def schedule(self):
        return dict(enabled=True, last_tick=self.last_tick and self.last_tick.isoformat(timespec='seconds'),
                    next_tick=self.next_tick and self.next_tick.isoformat(timespec='seconds'))

    def status(self, mid):
        """What this merchant may see. Errors are named by type only, never by content."""
        return dict(self.schedule(), as_of=self.api.as_of.date().isoformat(), **self._status.get(mid, {}))

    # ------------------------------------------------------------------------------------------ one merchant
    def _merchant(self, mid, stop):
        api, workflow = self.api, self.api.workflow
        head = api.db.active_release(mid)
        if not head:
            return
        rid = head['release_id']
        failures = self._failures.setdefault(mid, {})
        for key in [key for key in failures if key[0] in ('projection', 'recheck') and key[1] != rid]:
            del failures[key]
        # A new cut may only follow a finished projection of the last import.
        if self._try(mid, 'projection', rid, lambda: self._finish_projection(mid, rid)):
            self._try(mid, 'recheck', rid, lambda: self._recheck(mid, head, stop), bounded=False)
        pending = workflow.pending_events(mid)
        waiting = {event['event_id'] for event in pending}
        for key in [key for key in failures if key[0] == 'event' and key[1] not in waiting]:
            del failures[key]
        for event in pending:
            if stop and stop.is_set():
                return
            done = self._try(mid, 'event', event['event_id'], lambda: self._deliver(mid, event), name=event['event'])
            if not done and not workflow.optional(event):
                break   # Order matters: a revoked consent must never be overtaken by the older grant.
        cut, days = self._days(mid)
        clock = api.as_of.date()
        due = [day for day in days.values() if cut < day <= clock]
        self._status[mid] = dict(
            checked_through=cut.isoformat(), waiting_evidence=len(due),
            evidence_needed_on=max(due).isoformat() if due else None,
            next_recheck=min((day for day in days.values() if day > clock), default=None),
            pending_events=len(workflow.pending_events(mid)) if pending else 0)
        if self._status[mid]['next_recheck']:
            self._status[mid]['next_recheck'] = self._status[mid]['next_recheck'].isoformat()

    def _binding(self, mid):
        with self.api._lock:
            if mid not in self.api._index:   # A reload also prepares AI work, so leave it to a user request.
                raise DatabaseUnavailable('merchant is not loaded')
            return self.api.binding(mid)

    def _days(self, mid):
        """Committed cut and the recheck day of everything still waiting, without rebuilding the release."""
        store, rid = self.api.workflow.store, self.api.db.active_release(mid)['release_id']
        known = self._transit.get(mid)
        if not known or known[0] != rid:
            payload = self.api.db.get_release(rid)['payload']
            known = self._transit[mid] = (rid, datetime.fromisoformat(payload['as_of']).date(), {
                order['order_id']: date.fromisoformat(order['recheck_on']) for order in payload['orders']
                if order['money_state'] == 'in_transit' and order['recheck_on']})
        days = dict(known[2])
        for entry in store.list('Z6', CASE_KIND, mid):
            state = entry['payload']
            if state['status'] in WAITING and state['recheck_on']:
                days[entry['key']] = date.fromisoformat(state['recheck_on'])
        return known[1], days

    def _finish_projection(self, mid, rid):
        task = self.api.workflow.store.get('Z6', 'ReceiptProjection', mid, rid)
        if not task or not task['pending']:
            return
        ctx, release = self._binding(mid)
        with self.api._lock, merchant_lock(mid):   # Projecting a trial also reads the order index.
            if not _project(self.api, mid, ctx, release):
                raise VersionConflict('committed import is still not projected')

    def _recheck(self, mid, head, stop):
        store, clock = self.api.workflow.store, self.api.as_of
        cut, days = self._days(mid)
        due = [day for day in days.values() if cut < day <= clock.date()]
        projected = self.api.workflow.settled(mid, head['release_id'])
        if projected and not due:
            return
        ctx, release = self._binding(mid)
        if release.release_id != head['release_id']:
            return   # A user published meanwhile. The next tick reads that version.
        target = evidence_cut(ctx, release, clock) if due else None
        if target and min(due) <= target.date():
            result = evaluate_snapshot(replace(ctx, as_of=target))
            with self.api._lock, merchant_lock(mid):
                if stop and stop.is_set() or self.api.db.active_release(mid) != head:
                    return
                with store.transaction(mid):
                    self.api.db.publish(mid, publication_body(result, head))
                    moved = self._settle(result.context, result.release, base=release.release_id)
                self.api._releases[mid] = result
                self.api._index[mid] = self.api._entry(result.view)
                self.api._order_facts.pop(mid, None)
        elif not projected:
            if stop and stop.is_set():
                return
            moved = self._settle(ctx, release)
        else:
            return
        for state in moved:
            self._counts[mid][{'resolved': 'closed', 'reopened': 'reopened'}.get(state['status'], 'rescheduled')] += 1

    def _settle(self, ctx, release, base=None):
        mid, store = release.merchant_id, self.api.workflow.store
        with store.transaction(mid):
            moved = self.api.workflow.settle(ctx, release)
            if moved or base:
                record_audit(store, mid, Principal(SYSTEM, 'Finora', {mid: 'accountant'}), 'cases_rechecked',
                             release.release_id, dict(base_release_id=base, as_of=release.as_of, moves=[
                                 dict(case_key=state['case_ref']['case_key'], status=state['status'],
                                      recheck_on=state['recheck_on']) for state in moved]))
        return moved

    def _deliver(self, mid, event):
        ctx, release = self._binding(mid)
        store = self.api.workflow.store
        with store.transaction(mid):
            store.require_active_release(mid, release.release_id)
            if not store.get('Z10', 'event_receipt', mid, event['event_id']):
                self.api.workflow.deliver(ctx, release, event)

    # ----------------------------------------------------------------------------------------------- retries
    def _try(self, mid, kind, ref, work, *, name=None, bounded=True):
        """Run one piece of work. Failures back off 1, 2, 4, 8 ticks; bounded work then stops and stays visible."""
        failures = self._failures.setdefault(mid, {})
        previous = failures.get((kind, ref))
        if previous and (previous['gave_up'] or self._ticks < previous['retry_tick']):
            return False
        try:
            work()
        except Exception as exc:
            attempts = previous['attempts'] + 1 if previous else 1
            gave_up = bounded and attempts >= MAX_ATTEMPTS
            failures[kind, ref] = dict(kind=kind, name=name or kind, attempts=attempts, error=type(exc).__name__,
                                       at=datetime.now(timezone.utc).isoformat(timespec='seconds'), gave_up=gave_up,
                                       retry_tick=self._ticks + min(8, 2 ** (attempts - 1)))
            if gave_up:
                _LOG.warning('Case monitor stopped retrying %s after %d attempts: %s', name or kind, attempts,
                             type(exc).__name__)
                self._audit_failure(mid, ref, failures[kind, ref])
            return False
        failures.pop((kind, ref), None)
        return True

    def _audit_failure(self, mid, ref, failure):
        try:
            record_audit(self.api.workflow.store, mid, Principal(SYSTEM, 'Finora', {mid: 'accountant'}),
                         'monitoring_failed', ref, {key: failure[key] for key in ('kind', 'name', 'attempts', 'error')})
        except DatabaseUnavailable:
            pass   # The status still shows the failure.

    def _failed(self, mid):
        return [{key: item[key] for key in ('kind', 'name', 'attempts', 'error', 'at', 'gave_up')}
                for item in self._failures.get(mid, {}).values()]


def start_monitor(api):
    """FINORA_MONITOR_SECONDS sets the interval (default 300). Zero or a negative value turns the scheduler off."""
    try:
        seconds = float(os.getenv('FINORA_MONITOR_SECONDS') or DEFAULT_SECONDS)
    except ValueError:
        seconds = DEFAULT_SECONDS
    if not isfinite(seconds):
        seconds = DEFAULT_SECONDS
    if seconds <= 0:
        return lambda: None
    seconds = min(TIMEOUT_MAX, max(1, seconds))
    api.monitor = CaseMonitor(api, seconds)
    return run_every('case-monitor', seconds, api.monitor.tick, first=min(FIRST_DELAY, seconds), join=10)
