"""Share trial results across finance roles. Only the owner records a real-world change."""
from backend.governance.authz import require
from backend.orchestrator import trials
from backend.presentation.journey import CHANNEL_VI
from backend.shared_state.errors import VersionConflict

from . import HttpError


def routes(api):
    def handle(operation):
        def run(match, query, body, principal):
            mid = match[0]
            require(principal, mid, 'select_strategy' if operation in ('record', 'time') else 'investigate')
            _, release = api.binding(mid)
            view, facts, _ = api._order_view(mid)
            if view['release_id'] != release.release_id or len(facts) != len(release.orders):
                raise HttpError(409, 'stale facts')
            store = api.workflow.store
            try:
                if operation == 'preview':
                    if query or set(body) != {'release_id', 'channel', 'method', 'days', 'start'}:
                        raise ValueError('invalid comparison')
                    if body['release_id'] != release.release_id:
                        raise VersionConflict('stale release')
                    return dict(merchant_id=mid, release_id=release.release_id,
                                metrics=trials.preview(release, facts, body))
                if operation in ('record', 'time'):
                    if api.workflow.degraded.get(mid):
                        raise VersionConflict('read-only')
                    write = trials.record_time if operation == 'time' else trials.record
                    result = write(store, principal, release, facts, body)
                else:
                    result = trials.tracking(store, release, facts)
            except ValueError as exc:
                raise HttpError(400, 'invalid trial') from exc
            for item in result['options'] + result['trials']:
                item['label'] = CHANNEL_VI.get(item['channel'], item['channel'])
            return result
        return run

    path = r'/api/merchants/([^/]+)/strategy/trials'
    return [('GET', path, handle('read')), ('POST', path + '/compare', handle('preview')),
            ('POST', path + '/time', handle('time')), ('POST', path, handle('record'))]
