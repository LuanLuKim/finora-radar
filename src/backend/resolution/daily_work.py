"""Named internal assignments, independent of proposal signatures and settlement."""
from datetime import date, datetime, timezone

from backend.agents.pii import mask_narrative, pii_values
from backend.governance.authz import require
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock

from .lifecycle import CASE_KIND

KIND = 'WorkAssignment'
SHIFT = 'shift'


def _view(entry):
    return dict(entry['payload'], version=entry['version'])


def board(store, mid):
    return dict(cases={item['key']: item['version'] for item in store.list('Z6', CASE_KIND, mid)},
                assignments={item['key']: _view(item) for item in store.list('Z6', KIND, mid)})


def history(store, mid, key):
    return [_view(entry) for entry in reversed(store.history('Z6', KIND, mid, key))]


def _day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError('invalid date')
    return value


def assign(store, ctx, release, principal, recipient, body):
    mid = release.merchant_id
    if not principal.explicit or require(principal, mid, 'investigate') != 'accountant':
        raise PermissionError('named accountant required')
    if require(recipient, mid, 'investigate') != 'accountant':
        raise PermissionError('recipient must be an accountant of this merchant')
    fields = {'release_id', 'version', 'recipient', 'note', 'case_key'}
    key = body['case_key']
    expected = fields | ({'start', 'end', 'basis', 'group'} if key == SHIFT else {'case_version', 'due'})
    if (set(body) != expected or not isinstance(key, str) or not key or
            type(body['version']) is not int or body['version'] < 0 or
            not isinstance(body['note'], str) or not 1 <= len(body['note'].strip()) <= 350 or
            body['recipient'] != recipient.account_id):
        raise ValueError('invalid assignment')
    if body['release_id'] != release.release_id:
        raise VersionConflict('stale release')
    today = ctx.as_of.date().isoformat()
    note = body['note'].strip()
    private = {value for records in ctx.snapshot.collections.values() for row in records
               if row.merchant_id == mid for value in pii_values(row.fields)}
    if mask_narrative(note, known_values=private) != note:
        raise ValueError('remove personal details')
    payload = dict(merchant_id=mid, release_id=release.release_id, as_of=today, case_key=key, note=note,
                   actor=principal.account_id, author_name=principal.name, recipient=recipient.account_id,
                   recipient_name=recipient.name, at=datetime.now(timezone.utc).isoformat())
    with merchant_lock(mid):
        store.require_active_release(mid, release.release_id)
        guard = None
        if key == SHIFT:
            if (not _day(body['start']) <= _day(body['end']) <= today or
                    body['basis'] not in ('bank_date', 'ordered_at') or body['group'] not in ('all', 'review')):
                raise ValueError('invalid handover period')
            payload.update({k: body[k] for k in ('start', 'end', 'basis', 'group')})
        else:
            if type(body['case_version']) is not int or _day(body['due']) < today:
                raise ValueError('invalid internal deadline or case version')
            case = store.get('Z6', CASE_KIND, mid, key)
            if (not case or case['status'] in ('no_action', 'resolved') or
                    ((case.get('current_financial') or {}).get('case_ref') or {}).get('release_id') != release.release_id):
                raise VersionConflict('inactive case')
            guard = dict(zone='Z6', kind=CASE_KIND, key=key, version=body['case_version'])
            payload.update(due=body['due'], case_version=body['case_version'])
        receipt = store.put('Z6', KIND, mid, key, payload, 'resolution', body['version'], active_guard=guard)
        return dict(payload, version=receipt['version'])
