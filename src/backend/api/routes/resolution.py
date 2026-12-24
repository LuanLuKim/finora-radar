"""Expose scoped C06 queue, approval, handoff, progress and audit."""
from __future__ import annotations

from typing import TYPE_CHECKING

from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.governance.lineage import case_audit
from backend.resolution import api as lifecycle
from backend.resolution.binding import PROPOSAL_KIND
from backend.resolution.lifecycle import InvalidTransition
from backend.shared_state.zones import ZoneStore

from . import HttpError, Route
from .recovery import ReleaseBinding

if TYPE_CHECKING:
    from ..server import FinoraApi


def routes(api: FinoraApi) -> list[Route]:
    store, bind = ZoneStore(api.db), ReleaseBinding(api)
    prefix = r'/api/merchants/([^/]+)'
    cases = f'{prefix}/cases/([^/]+)'
    proposals = f'{prefix}/proposals/([^/]+)'

    def handle(operation: str, permission: str):
        def request(match: tuple[str, ...], query: dict, body: dict, principal: Principal | None) -> dict:
            mid = match[0]
            case_key = match[1] if len(match) == 2 else None
            if principal is None:
                raise PermissionError('principal required')
            require(principal, mid, permission)
            try:
                if operation == 'queue':
                    ctx, release = bind(mid)
                    lifecycle.evaluate_outcomes(store, release, ctx=ctx)
                    lifecycle.sync_cases(store, release)
                    return {'queue': lifecycle.queue(store, mid)}
                if operation in {'approve', 'reject'}:
                    if (set(body) - {'version', 'note', 'refund_verification'} or type(body.get('version')) is not int
                            or ('refund_verification' in body and (operation != 'approve'
                                or not isinstance(body['refund_verification'], dict)))
                            or body['version'] < 1 or not isinstance(body.get('note', ''), str)):
                        raise HttpError(400, 'provide an integer version and an optional text note')
                    item = next((entry for entry in store.list('Z5', PROPOSAL_KIND, mid)
                                 if entry['payload']['proposal_id'] == case_key), None)
                    if item is None:
                        raise HttpError(404, 'proposal not found')
                    ctx, release = bind(mid)
                    lifecycle.evaluate_outcomes(store, release, ctx=ctx)
                    if item['payload']['release_id'] != release.release_id:
                        raise HttpError(409, 'proposal release is no longer current')
                    args = (store, mid, principal, item['key'], body['version'], body.get('note', ''))
                    if operation == 'approve':
                        record = lifecycle.approve(*args, release=release, resolve_approver=api.principal,
                                                   refund_verification=body.get('refund_verification'))
                    else:
                        record = lifecycle.reject(*args)
                    return {'approval': record.to_dict()}
                if operation == 'handoff':
                    proposal_id, version = body.get('proposal_id'), body.get('version')
                    if (set(body) != {'proposal_id', 'version'} or not isinstance(proposal_id, str)
                            or not proposal_id.strip() or type(version) is not int or version < 1):
                        raise HttpError(400, 'provide the approved proposal ID and version')
                    ctx, release = bind(mid)
                    lifecycle.evaluate_outcomes(store, release, ctx=ctx)
                    return {'handoff': lifecycle.handoff(store, mid, principal, case_key, release,
                                                         expected_proposal=(proposal_id, version),
                                                         resolve_approver=api.principal).to_dict()}
                if operation == 'audit':
                    if lifecycle.get_case(store, mid, case_key, principal) is None:
                        raise HttpError(404, 'case not found')
                    values = query.get('version')
                    if query and (set(query) != {'version'} or len(values) != 1 or not values[0].isdecimal()
                                  or len(values[0]) > 9 or int(values[0]) < 1):
                        raise HttpError(400, 'invalid audit version')
                    return {'audit': case_audit(store, mid, case_key, int(values[0]) if values else None)}
                ctx, release = bind(mid)
                lifecycle.evaluate_outcomes(store, release, ctx=ctx)
                lifecycle.sync_cases(store, release)
                if operation == 'progress':
                    binding = {'handoff_id', 'release_id'}
                    supplied = (binding | {'credit_ref'}).intersection(body)
                    if (set(body) - {'status', 'note', 'partner_reference', 'credit_ref'} - binding
                            or supplied and not binding <= supplied
                            or any(not isinstance(body[k], str) or not body[k] for k in supplied)
                            or not isinstance(body.get('status'), str)
                            or not isinstance(body.get('note', ''), str)):
                        raise HttpError(400, 'provide a progress status and optional text note')
                    return {'progress': lifecycle.report_progress(
                        store, mid, principal, case_key, body['status'], body.get('note', ''),
                        partner_reference=body.get('partner_reference'), ctx=ctx, release=release,
                        observed=(body['handoff_id'], body['release_id']) if 'handoff_id' in body else None,
                        credit_ref=body.get('credit_ref'))}
                case = lifecycle.get_case(store, mid, case_key, principal, ctx=ctx, release=release)
                if case is None:
                    raise HttpError(404, 'case not found')
                return {'case': case}
            except KeyError as exc:
                raise HttpError(404, 'case not found') from exc
            except lifecycle.ApprovalRequired as exc:
                role = 'accountant' if not exc.signed and exc.required == 2 else 'owner_or_accountant'
                raise HttpError(409, 'approval_required', public=dict(error='approval_required', signed=exc.signed,
                                                                     required=exc.required, next_role=role)) from exc
            except InvalidTransition as exc:
                raise HttpError(409, str(exc)) from exc
            except ValueError as exc:
                raise HttpError(400, str(exc)) from exc

        return request

    return [('GET', f'{prefix}/queue', handle('queue', 'read')),
            ('GET', cases, handle('get', 'read')),
            ('POST', f'{proposals}/approve', handle('approve', 'approve_1')),
            ('POST', f'{proposals}/reject', handle('reject', 'approve_1')),
            ('POST', f'{cases}/handoff', handle('handoff', 'handoff')),
            ('POST', f'{cases}/progress', handle('progress', 'handoff')),
            ('GET', f'{cases}/audit', handle('audit', 'read'))]
