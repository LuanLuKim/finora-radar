"""Project current unanswered questions and record human-only dispositions."""
from __future__ import annotations

from collections.abc import Collection
from datetime import datetime, timezone
from typing import Literal

from backend.agents.pii import mask_narrative
from backend.common.canonical import digest, to_plain
from backend.contracts.cases import cause_status, contested_refs
from backend.contracts.models import CaseRef, HumanDisposition, InvestigationReport
from backend.governance.audit import record_audit
from backend.governance.evidence import human_review
from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease
from backend.shared_state.zones import ZoneStore

from .api import get_report
from .scope import RECORD_FIELDS, CaseScope


DISPOSITION_KIND = 'HumanDisposition'
Disposition = Literal['confirmed', 'corrected', 'rejected']
_TASK_QUESTIONS = {
    'ambiguous_match': 'Chứng từ gốc ghi mã giao dịch nào cho khoản này?',
    'missing_rows': 'Có thể bổ sung dòng mà chứng từ khác nhắc tới, nhưng sổ này chưa có không?',
    'coverage_gap': 'Có thể bổ sung chứng từ cho kỳ đối soát đang thiếu không?',
    'rail_unverified': 'Biên nhận giao dịch ghi phương thức thanh toán nào?',
    'transfer_surplus': 'Khách có nói phần tiền dư là trả cho đơn khác, tiền tip hay chuyển nhầm không?',
    'unexplained_residual': 'Bảng kê đối tác có khoản điều chỉnh nào chưa được giải thích không?',
}


def get_questions(scope: CaseScope, report: InvestigationReport | None = None) -> list[dict]:
    """Combine live engine tasks with still-unanswered AI gap hints."""
    questions: dict[tuple[str, str], dict] = {}
    for task in scope.tasks:
        fact = (task.target, task.kind)
        questions[fact] = {'question_key': task.task_key, 'task_version': task.task_version,
                           'source': 'engine', 'what': _TASK_QUESTIONS.get(task.kind, 'Chứng từ nào có thể làm rõ khoản này?'),
                           'holder': scope.responsible_party or 'accountant', 'options': ['provide', 'unknown']}
    if report and scope.case.money_state != 'in_transit' and (report.merchant_id, report.release_id, report.case_key) == (
            scope.case.merchant_id, scope.case.release_id, scope.case.case_key):
        for gap in report.trace.get('question_gaps', []):
            ref, name = gap['ref'], gap['field']
            record = scope.records.get(ref)
            if (record is None or name not in RECORD_FIELDS.get(record.collection, '').split()
                    or name not in record.fields or record.fields[name] is not None):
                continue
            questions.setdefault((ref, name), {'question_key': f'Q-{digest([scope.case.merchant_id, ref, name])[:20]}',
                                 'source': 'ai_hint', 'what': gap['what'], 'holder': gap['holder'],
                                 'options': ['provide', 'unknown']})
    return list(questions.values())


class ReasonRequired(ValueError):
    """R13.1: changing or rejecting a finding needs a written reason."""


def finding_basis(ctx: EvaluationContext, release: FinancialStateRelease, case: CaseRef) -> str:
    """Identify the facts an accountant confirms. The same facts in a later release keep the same basis."""
    keys, ids = set(case.finding_keys), set(case.obligation_ids)
    findings = sorted((f for f in release.findings if f.finding_key in keys), key=lambda f: f.finding_key)
    contested = contested_refs(release)
    refs = {ref for f in findings for ref in f.evidence}
    records = sorted((ref, {name: record.get(name) for name in names.split()})
                     for collection, names in RECORD_FIELDS.items() for record in ctx.snapshot.records(collection)
                     if record.merchant_id == case.merchant_id and (ref := record.ref.short()) in refs)
    return digest(to_plain([
        case.merchant_id, case.case_key, case.money_state,
        [(f.finding_key, f.version, cause_status(f, contested)) for f in findings],
        sorted((o.obligation_id, o.version, o.kind, o.counterparty, o.amount_vnd, o.status, o.pending_vnd)
               for o in release.obligations if o.obligation_id in ids),
        records]))


def get_disposition(store: ZoneStore, merchant_id: str, case_key: str) -> HumanDisposition | None:
    payload = store.get('Z4b', DISPOSITION_KIND, merchant_id, case_key)
    return HumanDisposition.from_dict(payload) if payload is not None else None


def record_disposition(store: ZoneStore, principal: Principal, case_key: str, disposition: Disposition,
                       corrected_code: str | None, note: str, save_as_knowledge: bool, *,
                       case: CaseRef | None = None, allowed_codes: Collection[str] | None = None,
                       known_pii: Collection[str] = (), evidence_status: str | None = None,
                       reviewed_version: int | None = None, basis: str | None = None) -> HumanDisposition:
    """Append scoped human context, never replace C02 findings, amounts or evidence.

    ``basis`` ties a confirmation to the facts it covers. Without it the review cannot open a money proposal.
    """
    if case is not None:
        mid = case.merchant_id
        role = require(principal, mid, 'dispose')
        if case.case_key != case_key:
            raise KeyError('case not found')
        release_id = case.release_id
    else:
        matches = [report for mid in principal.roles if (report := get_report(store, mid, case_key)) is not None]
        if len(matches) != 1:
            raise PermissionError('a uniquely scoped case is required')
        mid = matches[0].merchant_id
        role = require(principal, mid, 'dispose')
        release_id = matches[0].release_id
    if disposition not in ('confirmed', 'corrected', 'rejected') or type(save_as_knowledge) is not bool:
        raise ValueError('invalid disposition')
    if disposition == 'confirmed' and role != 'accountant':
        raise PermissionError('an accountant must confirm the finding')
    if not isinstance(note, str) or len(note) > 2000:
        raise ValueError('note must contain at most 2000 characters')
    if disposition != 'confirmed' and not note.strip():
        raise ReasonRequired('Cần ghi lý do khi sửa hoặc bác bỏ nguyên nhân.')
    if disposition == 'corrected':
        if (not isinstance(corrected_code, str) or not corrected_code.isascii() or len(corrected_code) > 80
                or not corrected_code.replace('_', '').isalnum()
                or (allowed_codes is not None and corrected_code not in allowed_codes)):
            raise ValueError('correction must use a known cause code')
    elif corrected_code is not None:
        raise ValueError('corrected_code requires a corrected disposition')
    if evidence_status is not None and not (
            evidence_status == 'reported_remittance' and case and case.primary_code == 'COD_NOT_REMITTED'
            and disposition == 'rejected' or evidence_status == 'reviewed_original' and disposition == 'confirmed'
            and note.strip()):
        raise ValueError('invalid evidence status')
    result = HumanDisposition(case_key, disposition, corrected_code, mask_narrative(note, known_values=known_pii),
                              principal.account_id, datetime.now(timezone.utc).isoformat(), save_as_knowledge)
    with store.transaction(mid):
        if case is not None:
            store.require_active_release(mid, release_id)
        current = store.get_entry('Z4b', DISPOSITION_KIND, mid, case_key)
        previous = human_review(store, mid, case_key)
        if evidence_status == 'reviewed_original':
            if (type(reviewed_version) is not int or reviewed_version != previous.get('version')
                    or previous['status'] == 'reviewed_original'):
                raise ValueError('check the current evidence before releasing the hold')
        elif disposition == 'confirmed' and previous:
            evidence_status = previous['status']
        payload = {**result.to_dict(), 'release_id': release_id, 'evidence_basis': 'human_confirmed',
                   'evidence_status': evidence_status, 'role': role, 'actor_name': principal.name,
                   'finding_basis': basis}
        if evidence_status == 'reviewed_original' and previous['status'] == 'reviewed_original':
            payload['evidence_version'] = previous['version']
        receipt = store.put('Z4b', DISPOSITION_KIND, mid, case_key, payload, 'investigation',
                            current['version'] if current else 0)
        details = {'case_key': case_key, 'release_id': release_id, 'version': receipt['version'],
                   'disposition': disposition, 'corrected_code': corrected_code, 'actor': result.actor,
                   'evidence_status': evidence_status, 'role': role, 'at': result.at,
                   'save_as_knowledge': save_as_knowledge, 'evidence_basis': 'human_confirmed'}
        record_audit(store, mid, principal, 'HumanDispositionRecorded', case_key, details)
        store.emit('HumanDispositionRecorded', mid, [case_key], details)
    return result
