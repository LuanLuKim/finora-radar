"""An accountant can flag one channel review plan for this shop's owner."""
from datetime import datetime, timezone

from backend.channel_review.artifacts import RUN_KEY, RUN_KIND
from backend.channel_review.owner import issue_plans, verified_plan
from backend.common.canonical import digest
from backend.governance.audit import record_audit
from backend.governance.authz import require
from backend.shared_state.errors import VersionConflict

KIND = 'ImprovementSuggestion'


def _candidates(release, rows):
    """Bind the sender's endorsement to the exact wording, scope and financial release."""
    for row in rows:
        cards = issue_plans(row, include_accountant=True)
        if row['decision'] in ('add', 'drop', 'change_provider'):
            cards.append(dict(verified_plan=verified_plan(row, include_accountant=True), decision=row['decision'],
                              approved_rationale=row['rationale']))
        for card in cards:
            plan = card['verified_plan']
            key = digest([release.merchant_id, release.release_id, card['decision'], plan, card['approved_rationale'],
                          card.get('process_trial')])
            yield dict(id=key, decision=card['decision'],
                       **{field: plan[field] for field in ('channel', 'method', 'partner', 'code')})


def _view(candidate, payload):
    sent = {k: payload[k] for k in ('author_name', 'at', 'note', 'seen_at')} if payload else None
    return dict(candidate, sent=sent)


def suggestions(store, release, rows, *, sent_only=False):
    candidates = list(_candidates(release, rows))
    if not candidates:
        return []
    saved = {entry['key']: entry['payload'] for entry in store.list('Z7c', KIND, release.merchant_id)}
    return [_view(item, saved.get(item['id'])) for item in candidates if not sent_only or item['id'] in saved]


def suggest(store, release, principal, body, review):
    """``review`` recomputes the channel rows under the lock this transaction holds."""
    mid = release.merchant_id
    action = body.get('action')
    fields = {'action', 'id', 'release_id'}
    if action == 'send':
        fields.add('note')
    if (action not in ('send', 'seen') or set(body) != fields
            or any(not isinstance(body[k], str) for k in fields)
            or not body['id'] or not body['release_id']):
        raise ValueError('invalid suggestion')
    role = require(principal, mid, 'propose')
    if not principal.explicit or role != ('accountant' if action == 'send' else 'owner'):
        raise PermissionError('invalid suggestion role')
    note = body.get('note', '').strip()
    if len(note) > 500 or any((ord(c) < 32 and c not in '\n\r\t') or 0xd800 <= ord(c) <= 0xdfff for c in note):
        raise ValueError('invalid suggestion note')
    with store.transaction(mid):
        if body['release_id'] != release.release_id:
            raise VersionConflict('stale recommendation')
        item = next((r for r in _candidates(release, review()) if r['id'] == body['id']), None)
        if not item:
            raise VersionConflict('suggestion no longer available')
        run = store.get_entry('Z7a', RUN_KIND, mid, RUN_KEY)
        key = item['id']
        entry = store.get_entry('Z7c', KIND, mid, key)
        saved = entry['payload'] if entry else None
        now = datetime.now(timezone.utc).isoformat()
        if action == 'send':
            if saved:
                if saved['actor'] == principal.account_id and saved['note'] == note:
                    return _view(item, saved)
                raise VersionConflict('suggestion already sent')
            payload = dict(item, merchant_id=mid, release_id=release.release_id, run_version=run['version'],
                           actor=principal.account_id, author_name=principal.name, at=now, note=note, seen_at=None)
        else:
            if not saved:
                raise VersionConflict('suggestion not sent')
            if saved['seen_at']:
                return _view(item, saved)
            payload = dict(saved, seen_at=now, seen_by=principal.account_id)
        guard = dict(zone='Z7a', kind=RUN_KIND, key=RUN_KEY, version=run['version'])
        receipt = store.put('Z7c', KIND, mid, key, payload, 'orchestrator', entry['version'] if entry else 0,
                            expected_release_id=release.release_id, active_guard=guard)
        event = 'improvement_sent' if action == 'send' else 'improvement_seen'
        record_audit(store, mid, principal, event, key,
                     dict(release_id=release.release_id, channel=item['channel'], version=receipt['version']))
        return _view(item, payload)
