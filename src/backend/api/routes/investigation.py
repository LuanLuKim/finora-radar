"""Expose scoped C03/C04 reports, questions, dispositions and trace."""
from __future__ import annotations

from typing import TYPE_CHECKING

from backend.agents.pii import mask_pii
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease
from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.investigation import double_charge
from backend.investigation.api import get_report
from backend.investigation.human import ReasonRequired, get_disposition, get_questions
from backend.investigation.scope import CaseScope
from backend.investigation.tools import snapshot_pii
from backend.shared_state.zones import ZoneStore

from . import HttpError, Route, RouteHandler

if TYPE_CHECKING:
    from ..server import FinoraApi


def routes(api: FinoraApi) -> list[Route]:
    prefix = r'/api/merchants/([^/]+)/cases/([^/]+)'
    store = ZoneStore(api.db)
    def active_release(mid: str) -> str:
        return api.binding(mid)[1].release_id

    def bind(mid: str, case_key: str) -> tuple[EvaluationContext, FinancialStateRelease, CaseScope]:
        ctx, release = api.binding(mid)
        try:
            return ctx, release, CaseScope(ctx, release, case_key)
        except KeyError as exc:
            raise HttpError(404, 'case not found') from exc

    def handle(operation: str, permission: str) -> RouteHandler:
        def request(match: tuple[str, ...], query: dict[str, list[str]], body: dict,
                    principal: Principal | None) -> dict:
            mid, case_key = match
            if principal is None:
                raise PermissionError('principal required')
            require(principal, mid, permission)
            report = get_report(store, mid, case_key)
            if operation == 'report':
                if report is None or report.release_id != active_release(mid):
                    raise HttpError(404, 'current investigation report not found')
                disposition = get_disposition(store, mid, case_key)
                return {'report': report.to_dict(), 'disposition': disposition.to_dict() if disposition else None}
            ctx, release, scope = bind(mid, case_key)
            if operation == 'run':
                modes = query.get('mode', [])
                if modes and modes != ['fallback']:
                    raise HttpError(400, 'mode must be fallback when supplied')
                report = api.workflow.investigate(ctx, release, case_key, mode=modes[0] if modes else None)
                api.workflow.drain(ctx, release)
                return {'report': report.to_dict()}
            if operation == 'letters':
                if not isinstance(body, dict) or set(body) - {'sender', 'subject', 'text', 'release_id'}:
                    raise HttpError(400, 'invalid letter fields')
                if body.get('release_id') != release.release_id:
                    raise HttpError(409, 'case changed')
                if double_charge.trigger(scope) is None:
                    raise HttpError(400, 'letters_not_used', public=dict(error='letters_not_used', message='Hồ sơ này không có câu hỏi trừ tiền hai lần nên chưa dùng tới thư.'))
                try:
                    return {'letter': double_charge.attach_letter(store, mid, case_key, principal.account_id, body)}
                except ValueError as exc:
                    raise HttpError(400, 'invalid_letter', public=dict(error='invalid_letter', message=str(exc))) from exc
            if operation == 'questions':
                return {'questions': get_questions(scope, report)}
            if operation == 'trace':
                trace = [{**step.to_dict(), 'source_refs': [ref for ref in step.source_refs if ref in scope.records]}
                         for step in scope.trace]
                return {'case_key': case_key, 'release_id': release.release_id,
                        'trace': mask_pii(trace, known_values=snapshot_pii(scope, ctx.snapshot))}
            if operation == 'lesson':
                if not isinstance(body, dict) or set(body) - {'note', 'links', 'reach', 'release_id'}:
                    raise HttpError(400, 'invalid lesson fields')
                if body.get('release_id') != release.release_id:
                    raise HttpError(409, 'case changed')
                try:
                    return api.workflow.teach(ctx, release, case_key, principal, note=body.get('note', ''),
                                              links=body.get('links'), reach=body.get('reach', 'shop'))
                except ValueError as exc:
                    raise HttpError(400, 'invalid_lesson', public=dict(error='invalid_lesson', message=str(exc))) from exc
            if not isinstance(body, dict) or set(body) - {'disposition', 'corrected_code', 'note', 'save_as_knowledge',
                                                          'evidence_status', 'reviewed_version', 'release_id'}:
                raise HttpError(400, 'invalid disposition fields')
            if body.get('release_id', release.release_id) != release.release_id:
                raise HttpError(409, 'case changed')
            if body.get('disposition') == 'confirmed' and 'release_id' not in body:
                raise HttpError(400, 'name the release whose finding is confirmed')
            try:
                result = api.workflow.dispose(ctx, release, scope.case, principal, body.get('disposition'),
                                              corrected_code=body.get('corrected_code'), note=body.get('note', ''),
                                              save_as_knowledge=body.get('save_as_knowledge', False),
                                              allowed_codes=ctx.policy.root_causes.keys() | set(scope.codes),
                                              evidence_status=body.get('evidence_status'),
                                              reviewed_version=body.get('reviewed_version'),
                                              known_pii=snapshot_pii(scope, ctx.snapshot))
            except ReasonRequired as exc:
                raise HttpError(400, 'reason_required', public=dict(error='reason_required', message=str(exc))) from exc
            except ValueError as exc:
                raise HttpError(400, str(exc)) from exc
            return {'disposition': result.to_dict(), 'cause_status': scope.case.cause_status}

        request.model_work = operation in ('run', 'lesson')
        return request

    return [
        ('GET', f'{prefix}/investigation', handle('report', 'read')),
        ('POST', f'{prefix}/investigation/run', handle('run', 'investigate')),
        ('GET', f'{prefix}/questions', handle('questions', 'read')),
        ('POST', f'{prefix}/letters', handle('letters', 'investigate')),
        ('POST', f'{prefix}/lesson', handle('lesson', 'dispose')),
        ('POST', f'{prefix}/disposition', handle('disposition', 'dispose')),
        ('GET', f'{prefix}/trace', handle('trace', 'read')),
    ]
