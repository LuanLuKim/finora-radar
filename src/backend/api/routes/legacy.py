"""Compatibility routes for the existing merchant UI."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..session import accounts
from . import HttpError, Route

if TYPE_CHECKING:
    from ..server import FinoraApi


def _int(query: dict[str, list[str]], name: str, default: int) -> int:
    try:
        return int(query[name][0]) if name in query else default
    except ValueError as exc:
        raise HttpError(400, f'{name} must be an integer') from exc


def routes(api: FinoraApi) -> list[Route]:
    mid = r'(MCH-[A-Za-z0-9_-]+)'
    return [
        ('GET', r'/api/health', lambda match, query, body, principal: {k: v for k, v in api.health().items() if k not in ('last_run', 'merchants')}),
        ('GET', r'/api/account', lambda match, query, body, principal: api.account(principal)),
        ('GET', r'/api/principals', lambda match, query, body, principal: accounts()),
        ('GET', r'/api/merchants', lambda match, query, body, principal: api.merchants(principal)),
        ('GET', r'/api/merchants/([^/]+)/view', lambda match, query, body, principal: api.view(match[0], principal)),
        ('GET', rf'/api/merchants/{mid}/profile', lambda match, query, body, principal: api.profile(match[0], principal)),
        ('PUT', rf'/api/merchants/{mid}/contact', lambda match, query, body, principal: api.update_contact(
            match[0], body, principal)),
        ('GET', rf'/api/merchants/{mid}/orders', lambda match, query, body, principal: api.orders(
            match[0], query.get('q', [''])[0], query.get('state', [''])[0], _int(query, 'page', 1),
            _int(query, 'size', 20), principal=principal, channel=query.get('channel', [''])[0],
            cause=query.get('cause', [''])[0], ledger=query.get('view') == ['ledger'],
            sort=query.get('sort', [''])[0])),
        ('POST', r'/api/refresh', lambda match, query, body, principal: api.refresh_for(principal)),
    ]
