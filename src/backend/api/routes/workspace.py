"""Serve the release-bound accountant workspace."""
from backend.governance.authz import require
from backend.governance.decision_review import for_display
from backend.governance.validation import UnsafeRevision
from backend.orchestrator.review_work import recipient_work
from backend.presentation.accountant import current_case, dossier, named_people, teach_options, workspace
from backend.presentation.note import case_note
from backend.resolution.api import evaluate_outcomes
from backend.resolution import daily_work
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock

from . import HttpError
from ..account import DEMO_PROFILES
from ..receipts import _project


def routes(api):
    def handle(match, query, body, principal):
        mid = match[0]
        require(principal, mid, 'investigate')
        ctx, release = api.binding(mid)
        store = api.workflow.store
        pending = False
        if any(a.name.startswith(('receipts/', 'imports/')) for a in ctx.snapshot.artifacts):
            task = store.get('Z6', 'ReceiptProjection', mid, release.release_id)
            if task and task['pending']:
                # Browser reloads lose preview tokens. Resume only the already
                # committed projection, preserving the original confirmer.
                with api._lock, merchant_lock(mid):
                    pending = not _project(api, mid, ctx, release)
        api.workflow.ensure_cases(release)
        progress = api.workflow.progress.read(mid, release.release_id)
        progress['projection_pending_count'] = int(pending)
        try:
            result = dossier(store, ctx, release, match[1], principal) if len(match) == 2 else workspace(
                store, ctx, release)
            if len(match) == 2:
                result['people'] = named_people(ctx, result['report'], principal)
                result['teachable'] = teach_options(ctx, release, match[1], principal)
        except KeyError as exc:
            raise HttpError(404, 'case not found') from exc
        late = [row for row in ([result['case']] if len(match) == 2 else result['queue']) if row.get('reminder_due_on')]
        if late:
            for account_id in DEMO_PROFILES:
                try:
                    person = api.principal(account_id)
                except PermissionError:
                    continue
                if person.roles.get(mid) == 'owner':
                    for row in late:
                        row['escalate_to'] = person.name
                    break
        if len(match) == 1 and query.get('work') == ['1']:
            result['work'] = daily_work.board(store, mid)
            result['work']['improvements'] = recipient_work(
                store, release, principal, lambda: api.workflow.recommend(ctx, release))
            # The sign-in directory is global. Include only colleagues who may take this shop's cases.
            recipients = []
            if principal.explicit and principal.roles.get(mid) == 'accountant':
                for account_id in dict.fromkeys((principal.account_id, *DEMO_PROFILES)):
                    try:
                        candidate = api.principal(account_id)
                    except PermissionError:
                        continue
                    if candidate.roles.get(mid) == 'accountant':
                        recipients.append(dict(account_id=candidate.account_id, name=candidate.name))
            result['work']['recipients'] = recipients
        if api.binding(mid)[1].release_id != release.release_id:
            raise VersionConflict('workspace release changed')
        progress['monitoring'] = api.monitoring(mid)
        return {**result, 'degraded': sorted(api.workflow.degraded.get(mid, ())), 'ai_progress': progress}

    def progress(match, query, body, principal):
        mid, = match
        require(principal, mid, 'investigate')
        rid = api.binding(mid)[1].release_id
        store = api.workflow.store
        task = store.get('Z6', 'ReceiptProjection', mid, rid)
        state = api.workflow.progress.read(mid, rid)
        review = dict(passed=0, held=0)
        for entry in store.list('Z5', 'proposal', mid):
            proposal = entry['payload']
            if proposal['release_id'] != rid:
                continue
            check = for_display(proposal, store=store, merchant_id=mid)
            if check and check.get('blocking'):
                review['held'] += 1
            elif check and check.get('verdict') == 'pass':
                review['passed'] += 1
        head = api.db.active_release(mid)
        published = bool(head and head['release_id'] == rid)
        return dict(state, published=published, review=review, monitoring=api.monitoring(mid),
                    projection_pending_count=int(bool(task and task['pending'])))

    def work_history(match, query, body, principal):
        mid, key = match
        require(principal, mid, 'investigate')
        return {'history': daily_work.history(api.workflow.store, mid, key)}

    def assign(match, query, body, principal):
        mid = match[0]
        require(principal, mid, 'investigate')
        if not isinstance(body.get('recipient'), str) or 'case_key' not in body:
            raise HttpError(400, 'invalid assignment')
        if api.workflow.degraded.get(mid):
            raise HttpError(409, 'read-only')
        ctx, release = api.binding(mid)
        try:
            return daily_work.assign(api.workflow.store, ctx, release, principal,
                                     api.principal(body['recipient']), body)
        except VersionConflict:
            raise
        except ValueError as exc:
            raise HttpError(400, 'invalid assignment') from exc

    def note(match, query, body, principal):
        mid, key = match
        require(principal, mid, 'investigate')
        ctx, release = api.binding(mid)
        try:
            row = current_case(api.workflow.store, ctx, release, key, principal)
        except KeyError as exc:
            raise HttpError(404, 'case not found') from exc
        result = case_note(api.workflow.store, ctx, release, row['case'], api.workflow.llm)
        api.workflow.store.require_active_release(mid, release.release_id)
        return result

    def revise(match, query, body, principal):
        mid, key = match
        require(principal, mid, 'propose')
        version, message = body.get('version'), body.get('message')
        if set(body) - {'version', 'message'} or type(version) is not int or not isinstance(message, str):
            raise HttpError(400, 'provide the proposal version and the edited message')
        ctx, release = api.binding(mid)
        store = api.workflow.store
        evaluate_outcomes(store, release, ctx=ctx)
        try:
            proposal = api.workflow.revise(ctx, release, key, version, message, message, principal=principal)
        except KeyError as exc:
            raise HttpError(404, 'case not found') from exc
        except VersionConflict:
            raise
        except UnsafeRevision as exc:
            raise HttpError(400, 'unsafe revision') from exc
        except ValueError as exc:
            raise HttpError(409, str(exc)) from exc
        return {'proposal': proposal.to_dict()}

    prefix = r'/api/merchants/([^/]+)'
    cases = f'{prefix}/cases/([^/]+)'
    revise.model_work = note.model_work = True
    handle.snapshot_read = progress.snapshot_read = True
    return [('GET', f'{prefix}/ai-progress', progress),
            ('GET', f'{cases}/note', note), ('POST', f'{cases}/revise', revise),
            ('POST', f'{prefix}/assignments', assign), ('GET', f'{prefix}/assignments/([^/]+)', work_history),
            ('GET', f'{prefix}/workspace', handle), ('GET', f'{prefix}/cases/([^/]+)/workspace', handle)]
