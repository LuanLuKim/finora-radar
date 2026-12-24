"""Expose merchant-scoped C05 proposal creation."""
from __future__ import annotations

from typing import TYPE_CHECKING

from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.resolution.api import evaluate_outcomes
from backend.shared_state.zones import ZoneStore
from . import HttpError, Route

if TYPE_CHECKING:
    from ..server import FinoraApi


class ReleaseBinding:
    def __init__(self, api: FinoraApi):
        self.api = api

    def __call__(self, merchant_id: str):
        return self.api.binding(merchant_id)

def routes(api: FinoraApi) -> list[Route]:
    store, bind = ZoneStore(api.db), ReleaseBinding(api)

    def handle(match: tuple[str, ...], query: dict, body: dict, principal: Principal | None) -> dict:
        mid, case_key = match
        if principal is None:
            raise PermissionError('principal required')
        require(principal, mid, 'propose')
        if body:
            raise HttpError(400, 'proposal body must be empty; financial facts come from the release')
        ctx, release = bind(mid)
        evaluate_outcomes(store, release, ctx=ctx)
        try:
            def ensure_current():
                store.require_active_release(mid, release.release_id)
                return True

            proposal = api.workflow.propose(ctx, release, case_key, principal=principal,
                                           ensure_current=ensure_current)
        except KeyError as exc:
            raise HttpError(404, 'case not found') from exc
        except ValueError as exc:
            raise HttpError(409, str(exc)) from exc
        return {'proposal': proposal.to_dict()}

    handle.model_work = True
    return [('POST', r'/api/merchants/([^/]+)/cases/([^/]+)/propose', handle)]
