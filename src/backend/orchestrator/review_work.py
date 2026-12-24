"""Internal work from a channel review, independent of trials and signatures."""
from datetime import date, datetime, timezone

from backend.channel_review.artifacts import RUN_KEY, RUN_KIND
from backend.channel_review.owner import owner_context, plan_task, review_tasks
from backend.governance.audit import record_audit
from backend.governance.authz import require
from backend.shared_state.errors import VersionConflict
from .strategy import strategy_version

KIND = 'RecommendationAssignment'


def review_board(rows, release, context, assignments=()):
    previous = {entry['key']: entry for entry in assignments}
    board = {}
    for row in rows:
        if row['status'] == 'blocked':
            continue
        channel = row['channel']
        tasks = review_tasks(row, context.get(channel, {}))
        plan = plan_task(row)
        for task in [*tasks, plan]:
            entry = previous.get(task['task_id'])
            if entry:
                saved = entry['payload']
                stale = saved['release_id'] != release.release_id or saved['task'] != task
                task['assignment'] = dict(version=entry['version'], stale=stale, **{
                    k: saved[k] for k in ('recipient', 'recipient_name', 'due', 'author_name', 'at')})
        board[channel] = dict(review_priorities=tasks, plan_task=plan)
    return board


def _tasks(store, release, rows):
    board = review_board(rows, release, owner_context(store, release.merchant_id))
    return {task['task_id']: task for group in board.values()
            for task in [*group['review_priorities'], group['plan_task']]}


def recipient_work(store, release, principal, review):
    mid = release.merchant_id
    entries = [e for e in store.list('Z7c', KIND, mid) if e['payload']['recipient'] == principal.account_id]
    if not entries:
        return []
    current = _tasks(store, release, review())
    result = []
    for entry in entries:
        saved = entry['payload']
        stale = saved['release_id'] != release.release_id or current.get(entry['key']) != saved['task']
        result.append(dict(saved, version=entry['version'], stale=stale))
    return sorted(result, key=lambda item: (item['due'], item['task']['task_id']))


def assign(store, release, principal, recipient, body, review):
    mid = release.merchant_id
    require(principal, mid, 'select_strategy')
    if not principal.explicit or (require(recipient, mid, 'investigate') != 'accountant'
                                  and principal.account_id != recipient.account_id):
        raise PermissionError('only the owner or an accountant at this shop may receive work')
    if (set(body) != {'task_id', 'expected_version', 'release_id', 'recipient', 'due', 'version'}
            or any(type(body[k]) is not int or body[k] < 0 for k in ('expected_version', 'version'))
            or not all(isinstance(body[k], str) and body[k] for k in ('task_id', 'due', 'release_id'))
            or body['recipient'] != recipient.account_id or date.fromisoformat(body['due']).isoformat() != body['due']
            or body['due'] < release.as_of[:10]):
        raise ValueError('invalid review assignment')
    with store.transaction(mid):
        rows = review()
        run = store.get_entry('Z7a', RUN_KIND, mid, RUN_KEY)
        if body['release_id'] != release.release_id or body['expected_version'] != strategy_version(store, mid):
            raise VersionConflict('stale recommendation')
        task = _tasks(store, release, rows).get(body['task_id'])
        if not task:
            raise VersionConflict('review no longer available')
        payload = dict(merchant_id=mid, release_id=release.release_id, task=task, author_name=principal.name,
                       actor=principal.account_id, recipient=recipient.account_id, recipient_name=recipient.name,
                       due=body['due'], at=datetime.now(timezone.utc).isoformat(), run_version=run['version'])
        guard = dict(zone='Z7a', kind=RUN_KIND, key=RUN_KEY, version=run['version'])
        receipt = store.put('Z7c', KIND, mid, task['task_id'], payload, 'orchestrator', body['version'],
                            expected_release_id=release.release_id, active_guard=guard)
        record_audit(store, mid, principal, 'review_assigned', task['task_id'],
                     dict(recipient=recipient.account_id, due=body['due'], release_id=release.release_id,
                          version=receipt['version']))
        return dict(payload, version=receipt['version'])
