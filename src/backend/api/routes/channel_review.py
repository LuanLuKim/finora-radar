"""Serve channel observations and the rule-based channel review."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from backend.channel_review.owner import display_fields, issue_plans
from backend.channel_review.vpbank import fee_reference
from backend.common.canonical import to_plain
from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.knowledge.retrieval import list_items
from backend.orchestrator.review_work import assign
from backend.orchestrator.strategy import strategy_version
from backend.orchestrator.suggestions import suggest, suggestions
from backend.presentation import owner
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock
from backend.shared_state.zones import ZoneStore

from . import HttpError, Route
from ..account import DEMO_PROFILES

if TYPE_CHECKING:
    from ..server import FinoraApi


def _published(row):
    """The accountant sees the checked figures, the plan and its bookkeeping steps."""
    view = {k: v for k, v in row.items() if k not in ('related_issues', 'plan', 'questions')}
    view.update(display_fields(row, include_accountant=True), issue_plans=issue_plans(row, include_accountant=True))
    if alt := row['vpbank_alternative']:
        view['vpbank_alternative'] = {**alt, 'fee_reference': fee_reference(alt)}
    return view


def routes(api: FinoraApi) -> list[Route]:
    prefix = r"/api/merchants/([^/]+)"
    store = ZoneStore(api.db)

    def handler(operation: str, permission: str):
        def request(match: tuple[str, ...], query: dict[str, list[str]], body: dict,
                    principal: Principal | None) -> dict:
            merchant_id, = match
            if principal is None:
                raise PermissionError("principal required")
            role = require(principal, merchant_id, permission)
            ctx, release = api.binding(merchant_id)
            release_id = release.release_id
            if operation == 'suggest':
                if query:
                    raise HttpError(400, 'invalid suggestion')
                try:
                    return suggest(store, release, principal, body,
                                   lambda: api.workflow.recommend(ctx, release))
                except ValueError as exc:
                    raise HttpError(400, 'invalid suggestion') from exc
            if operation == 'assign':
                if query or not isinstance(body.get('recipient'), str):
                    raise HttpError(400, 'invalid review assignment')
                try:
                    return assign(store, release, principal, api.principal(body['recipient']), body,
                                  lambda: api.workflow.recommend(ctx, release))
                except VersionConflict:
                    raise
                except ValueError as exc:
                    raise HttpError(400, 'invalid review assignment') from exc
            if query.get('view') == ['owner']:
                if operation == 'channels':
                    return owner.channels(release, ctx)
                if operation == 'read':
                    with merchant_lock(merchant_id):
                        rows = api.workflow.recommend(ctx, release)
                        result = dict(owner.recommendations(store, release, rows,
                                                            include_assignments=principal.explicit and role == 'owner'),
                                      merchant_id=merchant_id, version=strategy_version(store, merchant_id))
                    if role == 'owner':
                        if principal.explicit:
                            recipients = [dict(account_id=principal.account_id, name=principal.name, self=True)]
                            for account_id in DEMO_PROFILES:
                                try:
                                    candidate = api.principal(account_id)
                                except PermissionError:
                                    continue
                                if candidate.roles.get(merchant_id) == 'accountant':
                                    recipients.append(dict(account_id=account_id, name=candidate.name))
                            result['recipients'] = recipients
                        # Human reminders are displayed beside structured goals; never feed free text to the ranker.
                        rows = list_items(store, merchant_id, datetime.now(timezone.utc), tier='verified')
                        result['reminders'] = [
                            dict(statement=item['statement'], valid_to=item.get('valid_to'),
                                 confirmed_by=item['confirmed_by'])
                            for item in rows if item['usable_as_context'] and set(item['subject']) == {'topic'}
                            and item['subject']['topic'] in ('goal', 'constraint', 'business_context', 'channel_decision')
                        ]
                    return result
            if operation == "channels":
                baseline = release.metrics.get("channel_baseline")
                if baseline is None:
                    raise HttpError(409, "publish a release with channel analytics first")
                return to_plain(dict(merchant_id=merchant_id, release_id=release_id, as_of=release.as_of,
                                     coverage=release.coverage, **baseline))
            if operation == "read":
                rows = api.workflow.recommend(ctx, release)
                available = suggestions(store, release, rows) if principal.explicit and role == 'accountant' else []
                return dict(merchant_id=merchant_id, release_id=release_id, suggestions=available,
                            recommendations=[_published(row) for row in rows])

        request.snapshot_read = operation in ('read', 'channels')
        return request

    return [
        ("GET", f"{prefix}/channels$", handler("channels", "read")),
        ("GET", f"{prefix}/recommendations$", handler("read", "read")),
        ("POST", f"{prefix}/recommendations/assign$", handler("assign", "select_strategy")),
        ("POST", f"{prefix}/recommendations/suggest$", handler("suggest", "propose")),
    ]
