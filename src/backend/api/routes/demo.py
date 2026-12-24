"""Demo-only evidence playback and explicitly simulated post-cutoff outcomes."""
from backend.agents.pii import looks_personal
from backend.financial_intelligence.capture_replay import capture_replay
from backend.governance.authz import require
from backend.orchestrator.simulation import replay_outcome

from . import HttpError


def routes(api):
    if not getattr(api, 'demo', False):
        return []

    def handle(match, query, body, principal):
        mid, key = body.get('merchant_id'), body.get('case_key')
        if set(body) != {'merchant_id', 'case_key'} or not isinstance(mid, str) or not isinstance(key, str):
            raise HttpError(400, 'invalid_input')
        require(principal, mid, 'handoff')
        if not principal.explicit:
            raise PermissionError('explicit principal required')
        if key not in api.workflow.cases.get(mid, ()):
            raise HttpError(404, 'case not found')
        try:
            return {'simulated': True, 'outcome': replay_outcome(api, mid, key, principal)}
        except ValueError as exc:
            raise HttpError(409, 'stale_version') from exc

    def captures(match, query, body, principal):
        mid, key = match
        if not principal or not principal.explicit:
            raise PermissionError('explicit principal required')
        require(principal, mid, 'investigate')
        ctx, release = api.binding(mid)
        if ctx.merchant_id != mid:
            raise HttpError(404, 'case not found')
        try:
            result = capture_replay(ctx, release, key)
        except ValueError as exc:
            raise HttpError(409, 'stale_version') from exc
        if not result or looks_personal(key) or any(
                looks_personal(row[field]) for row in result['frames'] for field in ('payment_id', 'provider_txn_id')):
            raise HttpError(404, 'case not found')
        api.workflow.store.require_active_release(mid, release.release_id)
        return result

    return [('POST', '/api/demo/post-cutoff', handle),
            ('GET', r'/api/merchants/([^/]+)/cases/([^/]+)/capture-replay', captures)]
