"""Coordinate release consumers and replayable merchant-local events."""
from datetime import datetime
from pathlib import Path

from backend.agents.llm import ai_mode
from backend.channel_review.api import recommend
from backend.channel_review.owner import apply_owner_context, validate_owner_context
from backend.governance import consent
from backend.governance.authz import require
from backend.investigation.api import REPORT_KIND, get_report, run_investigation
from backend.investigation.human import DISPOSITION_KIND, finding_basis, record_disposition
from backend.investigation.lesson import teach
from backend.knowledge import api as knowledge
from backend.recovery.api import propose, revise
from backend.resolution import api as resolution
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock
from backend.shared_state.zones import ZoneStore


from .events import EVENTS
from .progress import Progress
from .strategy import strategy_version

def demo_cases():
    path = Path(__file__).resolve().parents[1] / 'api' / 'demo-cases.txt'
    return {merchant: tuple(keys.split(',')) for merchant, keys in
            (line.split(':', 1) for line in path.read_text(encoding='utf-8').splitlines() if line)}


class Orchestrator:
    def __init__(self, db, dataset, llm=None, *, demo=False):
        self.store = ZoneStore(db)
        self.dataset = dataset
        self.llm = llm
        self.cases = demo_cases() if demo else {}
        self.degraded = {}
        self.progress = Progress()
        self._projected = {}

    def seed_pending(self, roles):
        marker = self.store.get('Z10', 'demo_seed', min(roles), 'current') if roles else None
        return bool(marker and marker['pending'])

    def mark_seed(self, roles, pending):
        if roles and self.seed_pending(roles) != pending:
            self.store.put('Z10', 'demo_seed', min(roles), 'current', {'pending': pending}, 'orchestrator')

    def mark_preparation(self, release, pending):
        self.store.put('Z10', 'demo_preparation', release.merchant_id, 'current',
                       dict(release_id=release.release_id, pending=pending), 'orchestrator',
                       expected_release_id=release.release_id)

    def ensure_cases(self, release):
        mid = release.merchant_id
        if self._projected.get(mid) == release.release_id:
            return
        with merchant_lock(mid):
            if self._projected.get(mid) != release.release_id:
                self.store.require_active_release(mid, release.release_id)
                resolution.sync_cases(self.store, release)
                self._projected[mid] = release.release_id

    def publish(self, entry):
        ctx, release = entry.context, entry.release
        mid = release.merchant_id
        store = self.store
        with merchant_lock(mid):
            store.require_active_release(mid, release.release_id)
            self.degraded[mid] = set()
            try:
                result = knowledge.build_knowledge(store, ctx, release, ctx.as_of, dataset=self.dataset)
            except Exception:
                result = {'status': 'degraded'}
            if result.get('status') == 'degraded':
                self.degraded[mid].add('knowledge')
            resolution.evaluate_outcomes(store, release, ctx=ctx)
            self.ensure_cases(release)
            cases = [row for row in resolution.queue(store, mid) if not row.get('check_and_close')]
        configured = self.cases.get(mid, ())
        priorities = [row['case_ref']['case_key'] for row in cases[:1]]
        active = {row['case_ref']['case_key']: row for row in cases}
        keys = [key for key in dict.fromkeys((*configured, *priorities)) if key in active]
        for key in keys:
            # The foreground may have completed this case since the worker started.
            try:
                with self.progress.operation(release, 'case', key) as job:
                    store.require_active_release(mid, release.release_id)
                    latest = store.get('Z6', 'CaseLifecycle', mid, key)
                    if not latest or latest['status'] not in ('open', 'reopened'):
                        continue
                    report = get_report(store, mid, key)
                    if not report or report.release_id != release.release_id or key in configured:
                        self._investigate(ctx, release, key, mode=None if key in configured else 'off')
                    self.drain(ctx, release)
                    job['source'] = self._propose(ctx, release, key).source
            except VersionConflict:
                store.require_active_release(mid, release.release_id)
                continue
        self.drain(ctx, release)
        self.recommend(ctx, release)

    def investigate(self, ctx, release, key, *, mode=None):
        with self.progress.operation(release, 'investigation', key) as job:
            report = self._investigate(ctx, release, key, mode=mode)
            job['source'] = report.source
            return report

    def _investigate(self, ctx, release, key, *, mode=None):
        mid = release.merchant_id
        try:
            report = run_investigation(self.store, ctx, release, key, self.llm, ctx.as_of,
                                       mode=mode or ai_mode())
        except (KeyError, ValueError, VersionConflict):
            raise
        except Exception:
            self.degraded.setdefault(mid, set()).add('investigation_ai')
            report = run_investigation(self.store, ctx, release, key, None, ctx.as_of, mode='off',
                                       use_knowledge=False)
        if mode not in ('off', 'fallback') and ai_mode() != 'off' and report.source == 'fallback':
            self.degraded.setdefault(mid, set()).add('investigation_ai')
        return report

    def teach(self, ctx, release, key, principal, **lesson):
        """Turn an accountant's solution into a tested lesson. Nothing is reused before a named confirmation."""
        with self.progress.operation(release, 'investigation', key) as job:
            result = teach(self.store, ctx, release, key, principal, self.llm, ctx.as_of, **lesson)
            job['source'] = 'ai' if result.get('check') == 'solved' else 'fallback'
        self.drain(ctx, release)
        return result

    def propose(self, ctx, release, key, **kwargs):
        with self.progress.operation(release, 'case', key) as job:
            proposal = self._propose(ctx, release, key, **kwargs)
            job['source'] = proposal.source
            return proposal

    def _propose(self, ctx, release, key, **kwargs):
        proposal = propose(self.store, ctx, release, key, self.llm, ctx.as_of, dataset=self.dataset, **kwargs)
        self.drain(ctx, release)
        if ai_mode() != 'off' and proposal.source == 'fallback':
            self.degraded.setdefault(release.merchant_id, set()).add('recovery_ai')
        return proposal

    def revise(self, ctx, release, key, version, message, body, *, principal):
        with self.progress.operation(release, 'case', key) as job:
            proposal = revise(self.store, ctx, release, key, version, message, body, principal=principal)
            self.drain(ctx, release)
            job['source'] = proposal.source
            return proposal

    def dispose(self, ctx, release, case, principal, disposition, **review):
        """Record the accountant's review and open or close the drafted plan with it, without a model call."""
        with self.store.transaction(release.merchant_id):
            record = record_disposition(self.store, principal, case.case_key, disposition, case=case,
                                        basis=finding_basis(ctx, release, case), **review)
            resolution.apply_disposition(self.store, release, case.case_key)
        self.drain(ctx, release)
        return record

    def recommend(self, ctx, release):
        return recommend(self.store, ctx, release, dataset=self.dataset)

    def decide_step_two(self, release, principal, key, proposal_id, version, decision, note, *, resolve_approver=None):
        record = resolution.decide_step_two(self.store, release, principal, key, proposal_id, version, decision, note,
                                            resolve_approver=resolve_approver)
        return dict(status='approved' if decision == 'approve' else 'rejected', approval=record.to_dict())

    def change_context(self, ctx, release, principal, expected, answers):
        return self._strategy(ctx, release, principal, expected, answers=validate_owner_context(answers))

    def select_strategy(self, ctx, release, principal, expected, channel, decision):
        if not isinstance(channel, str) or not isinstance(decision, str):
            raise ValueError('invalid strategy selection')
        return self._strategy(ctx, release, principal, expected, channel=channel, decision=decision)

    def _strategy(self, ctx, release, principal, expected, *, answers=None, channel=None, decision=None):
        mid, store = release.merchant_id, self.store
        require(principal, mid, 'select_strategy')
        with merchant_lock(mid):
            store.require_active_release(mid, release.release_id)
            options = {row['channel']: row['valid_actions'] for row in self.recommend(ctx, release)}
            if expected != strategy_version(store, mid):
                raise VersionConflict('recommendations changed')
            if answers is not None:
                if not answers or set(answers) - options.keys():
                    raise ValueError('unknown channel')
                event, subject = 'GoalsOrConstraintsChanged', release.release_id
                fields = dict(answers=answers, actor=principal.account_id)
                result = dict(status='updated')
            else:
                if decision not in options.get(channel, ()):
                    raise VersionConflict('option no longer eligible')
                event, subject = 'StrategySelected', channel
                fields = dict(decision=decision, actor=principal.account_id,
                              release_id=release.release_id, expected_version=expected)
                result = dict(channel=channel, selected=decision)
            store.emit(event, mid, [subject], fields)
            self.drain(ctx, release)
            revision = store.get_entry('Z10', 'strategy_revision', mid, 'current')
            store.put('Z10', 'strategy_revision', mid, 'current', {'expected_version': expected},
                      'orchestrator', revision['version'] if revision else 0)
            return dict(result, version=strategy_version(store, mid))

    def change_consent(self, ctx, release, principal, purpose, action, expected):
        mid, store = release.merchant_id, self.store
        require(principal, mid, 'consent')
        with merchant_lock(mid):
            current = store.get_entry('Z9', 'consent', mid, purpose)
            if expected != (current['version'] if current else 0):
                raise VersionConflict('consent version changed')
            command = consent.grant_consent if action == 'grant' else consent.revoke_consent
            record = command(store, mid, principal, purpose).to_dict()
            self.drain(ctx, release)
            return dict(version=expected + 1, record=record)

    def settle(self, ctx, release):
        """Move every case to the active release in one commit. Repeating it on the same data writes nothing."""
        mid, store, moved = release.merchant_id, self.store, []
        with store.transaction(mid):
            store.require_active_release(mid, release.release_id)
            # A case can close on its old plan and reopen for a reversal in the same evidence.
            for _ in range(3):
                step = resolution.evaluate_outcomes(store, release, ctx=ctx)
                if not step:
                    break
                moved += step
            resolution.sync_cases(store, release)
            if not self.settled(mid, release.release_id):
                store.put('Z10', 'case_settlement', mid, 'current', {'release_id': release.release_id}, 'orchestrator')
        return moved

    def settled(self, mid, release_id):
        """Whether every case has already been moved to this release."""
        marker = self.store.get('Z10', 'case_settlement', mid, 'current')
        return bool(marker and marker['release_id'] == release_id)

    def pending_events(self, mid):
        """Undelivered outbox events, oldest first."""
        handled = {row['key'] for row in self.store.list('Z10', 'event_receipt', mid)}
        return [event for event in self.store.outbox(mid) if event['event_id'] not in handled
                and (route := EVENTS.get(event['event'])) and route.delivery == 'outbox']

    def deliver(self, ctx, release, event):
        """Run the consumer once."""
        getattr(self, EVENTS[event['event']].handler)(ctx, release, event)
        self.store.put('Z10', 'event_receipt', release.merchant_id, event['event_id'], {'event': event['event']},
                       'orchestrator', 0)

    @staticmethod
    def optional(event):
        """Business memory only: later events do not depend on it."""
        return EVENTS[event['event']].consumers == ('C14',)

    def drain(self, ctx, release):
        mid = release.merchant_id
        with merchant_lock(mid):
            if ctx is not None:
                self.store.require_active_release(mid, release.release_id)
            for event in self.pending_events(mid):
                try:
                    self.deliver(ctx, release, event)
                except Exception:
                    if not self.optional(event):
                        raise
                    self.degraded.setdefault(mid, set()).add('knowledge')

    def _bind_plan(self, ctx, release, event):
        if event['attributes']['release_id'] == release.release_id:
            resolution.consume_plan_proposed(self.store, release.merchant_id, event)
            # A new plan may bring a deadline forward on the same release.
            self._projected.pop(release.merchant_id, None)

    def _apply_approval(self, ctx, release, event):
        resolution.consume_approval_recorded(self.store, release.merchant_id, event)

    def _harvest_investigation(self, ctx, release, event):
        fields = event['attributes']
        if fields['release_id'] != release.release_id or not fields['proposed_hypotheses']:
            return
        subject = knowledge.case_subject(ctx, release, fields['case_key'])
        if not subject:
            return
        for hypothesis in fields['proposed_hypotheses']:
            knowledge.submit_candidate(self.store, release.merchant_id, {
                **hypothesis, 'subject': {**subject, 'code': hypothesis['code']}}, 'investigation')

    def _harvest_disposition(self, ctx, release, event):
        fields, mid = event['attributes'], release.merchant_id
        if fields['release_id'] != release.release_id or fields['role'] != 'accountant':
            return
        key = event['subject_refs'][0]
        disposition = self.store.get('Z4b', DISPOSITION_KIND, mid, key, fields['version'])
        if (not disposition or disposition['case_key'] != key or disposition['actor'] != fields['actor']
                or disposition['release_id'] != release.release_id):
            return
        # A delayed event must not judge a report generated after the human review.
        reports = self.store.history('Z4a', REPORT_KIND, mid, key)
        cutoff = datetime.fromisoformat(disposition['at'])
        report = next((row['payload'] for row in reversed(reports)
                       if datetime.fromisoformat(row['created_at']) <= cutoff
                       and row['payload']['release_id'] == release.release_id), None)
        if report:
            knowledge.record_review(self.store, mid, disposition, report)
        if (disposition['disposition'] == 'rejected' or not fields['save_as_knowledge']
                or not disposition['save_as_knowledge'] or not disposition['note']):
            return
        subject = knowledge.case_subject(ctx, release, key)
        if not subject:
            return
        if disposition['corrected_code']:
            subject['code'] = disposition['corrected_code']
        knowledge.submit_candidate(self.store, mid, dict(subject=subject, statement=disposition['note'],
            source_refs=[f"disposition:{key}@{fields['version']}"]), fields['actor'])

    def _harvest_outcome(self, ctx, release, event):
        knowledge.record_case_outcome(self.store, release.merchant_id, event['subject_refs'][0], event['attributes'])

    def _apply_context(self, ctx, release, event):
        store, mid, fields = self.store, release.merchant_id, event['attributes']
        state = store.get_entry('Z8', 'owner_context', mid, 'current')
        if not state or state['payload'].get('event_id') != event['event_id']:
            # Z7a also contains earlier answers that legacy Z8 patches omitted.
            merged = apply_owner_context(store, mid, fields['answers'])
            store.put('Z8', 'owner_context', mid, 'current', {**fields, 'answers': merged, 'event_id': event['event_id']},
                      'orchestrator', state['version'] if state else 0)
        self.recommend(ctx, release)

    def _project_selection(self, ctx, release, event):
        store, mid = self.store, release.merchant_id
        key, fields = event['subject_refs'][0], event['attributes']
        current = store.get_entry('Z7c', 'selection', mid, key)
        if not current or current['payload'] != fields:
            store.put('Z7c', 'selection', mid, key, fields, 'orchestrator', current['version'] if current else 0)

    def _project_consent(self, ctx, release, event):
        store, mid = self.store, release.merchant_id
        key, fields = event['subject_refs'][0], event['attributes']
        current = store.get_entry('Z10', 'consent_state', mid, key)
        if not current or current['payload'] != fields:
            store.put('Z10', 'consent_state', mid, key, fields, 'orchestrator', current['version'] if current else 0)
