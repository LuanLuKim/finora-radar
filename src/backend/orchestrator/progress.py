"""Ephemeral liveness only. The database remains the authority for every result."""
from contextlib import contextmanager
from threading import Lock
from time import monotonic

from backend.agents.llm import observe_calls
from backend.shared_state.errors import VersionConflict


class Progress:
    def __init__(self):
        self._lock = Lock()
        self._stores = {}
        self._writers = set()

    def _state(self, release):
        mid = release.merchant_id
        row = self._stores.get(mid)
        if not row or row['release'] != release.release_id:
            row = self._stores[mid] = dict(release=release.release_id, pending=False, failed=False,
                                           revision=0, running={}, results={})
        return row

    def queue(self, release):
        with self._lock:
            state = self._state(release)
            if state['pending']:
                return False
            state.update(pending=True, failed=False, queued_at=monotonic())
            return True

    def finish(self, release, failed=False):
        with self._lock:
            state = self._stores.get(release.merchant_id)
            if state and state['release'] == release.release_id:
                state.update(pending=False, failed=failed)
                state['revision'] += 1

    @contextmanager
    def operation(self, release, kind, key):
        """Do not queue a second draft from a double click or a demo worker."""
        writer = (release.merchant_id, key)
        with self._lock:
            if writer in self._writers:
                raise VersionConflict('already preparing this case')
            self._writers.add(writer)
            state = self._state(release)
            job = state['running'][key] = {'started_at': monotonic()}

        def observe(event):
            with self._lock:
                job['since'] = monotonic() if event == 'waiting' else None
                if event in ('timeout', 'unavailable'):
                    job['error'] = event

        try:
            with observe_calls(observe):
                yield job
        finally:
            with self._lock:
                self._writers.remove(writer)
                state['running'].pop(key)
                state['results'][kind, key] = job
                state['revision'] += 1

    def read(self, mid, release_id):
        with self._lock:
            row = self._stores.get(mid)
            if not row or row['release'] != release_id:
                return dict(release_id=release_id, pending=False, pending_seconds=0, revision=0)
            jobs = list(row['running'].values())
            done = list(row['results'].values())
            starts = [j['started_at'] for j in jobs]
            if row['pending']:
                starts.append(row['queued_at'])
            return dict(release_id=release_id, pending=row['pending'] or bool(jobs),
                        pending_seconds=max(0, int(monotonic() - min(starts))) if starts else 0,
                        revision=row['revision'], failed=row['failed'],
                        slow=any(j.get('since') and monotonic() - j['since'] >= 6 for j in jobs),
                        unavailable=any(j.get('error') for j in jobs + done),
                        ai=sum(j.get('source') == 'ai' for j in done),
                        rules=sum(j.get('source') == 'fallback' for j in done))
