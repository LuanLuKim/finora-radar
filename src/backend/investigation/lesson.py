"""Learn from a case an accountant solved: rewrite the reason as a reusable lesson, then make the investigator
solve that case again with it before keeping it.

The lesson is context for later investigations. It never books money or changes a released finding.
"""
from __future__ import annotations

import re

from backend.agents.llm import LLM, ai_mode
from backend.agents.people import fold
from backend.agents.pii import looks_personal
from backend.agents.prompts import load_prompt
from backend.agents.runner import run_agent
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease
from backend.governance.audit import record_audit
from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.shared_state.zones import InMemoryZoneStore, ZoneStore

from .api import get_report, run_investigation
from .case_file import WORDING, case_file
from .human import get_disposition
from .links import checked_links
from .scope import CaseScope
from .tools import snapshot_pii

MIN_NOTE, MAX_NOTE, MAX_STATEMENT = 12, 1000, 600
SCOPES = ('channel', 'shop')
_SCHEMA = {'type': 'object', 'additionalProperties': False,
           'required': ['usable', 'statement', 'ask', 'same_as', 'conflicts_with', 'missed'],
           'properties': {'usable': {'type': 'boolean'}, 'statement': {'type': 'string', 'maxLength': MAX_STATEMENT},
                          'ask': {'type': 'string', 'maxLength': 300},
                          'missed': {'type': 'string', 'maxLength': 300}, 'same_as': {'type': ['string', 'null']}, 'conflicts_with': {'type': ['string', 'null']}}}
# A code, a long number or a person's label ties the text to one case, so it cannot be a lesson.
_ONE_CASE = re.compile(r'\b[A-Z]{2,}[-_]?\d{3,}\b|\d{4,}|\d{1,3}(?:[.,]\d{3})+|\bNgười [A-Z]{1,2}\b')
ASK = 'Dấu hiệu nào trong nội dung chuyển khoản hoặc ghi chú đơn giúp bạn nhận ra? Không ghi mã đơn, số tiền hay tên khách.'


_REASON = {
    'amounts_differ': 'Tổng tiền báo có chưa bằng tổng tiền các đơn đã chọn.',
    'credit_not_free': 'Có khoản báo có đã được phân bổ cho đơn khác.',
    'payment_not_open': 'Có đơn đã ghi nhận đủ tiền.',
    'paid_before_order': 'Khoản này về trước khi có đơn đã chọn.',
    'does_not_reconcile': 'Đối soát lại với cách ghép này thì đơn vẫn chưa khép.',
}


def options(scope: CaseScope) -> dict:
    """Free credits and open transfers the accountant may join. Real wording, for this shop's accountant only."""
    scope.widen()
    rows = scope.records.values()
    own = {order.order_id for order in scope.orders}
    credits = [dict(ref=row.ref.short(), amount_vnd=row.get('amount_vnd'), date=row.get('booking_date').isoformat(),
                    text=row.get('description') or '') for row in rows
               if row.collection == 'bank_statement' and scope.is_free_credit(row.key) and scope.partner_of(row) is None]
    payments = [dict(ref=row.ref.short(), order_id=row.get('order_id'), amount_vnd=row.get('amount_vnd'),
                     own=row.get('order_id') in own) for row in rows
                if row.collection == 'payments' and scope.is_open_transfer(row.key)]
    if not credits or not any(row['own'] for row in payments):
        return {}
    return dict(credits=sorted(credits, key=lambda row: (row['date'], row['ref'])),
                payments=sorted(payments, key=lambda row: (not row['own'], row['order_id'])))


def one_case_only(text: str) -> bool:
    return bool(_ONE_CASE.search(text)) or looks_personal(text)


def pairs(groups) -> set[tuple[str, str]]:
    return {(item['source'], item['target']) for group in groups for item in group['links']}


def _signs_exist(statement: str, note: str, scope: CaseScope) -> bool:
    """Every quoted sign must come from the accountant or from a record of this case."""
    seen = fold(' '.join([note, *(str(row.fields.get(name) or '') for row in scope.records.values()
                                  for name in WORDING.get(row.collection, ()))]))
    return all(fold(sign) in seen for sign in re.findall(r'["“]([^"”]+)["”]', statement))


def _answer(scope: CaseScope, links: list[dict], note: str) -> list[dict]:
    """The accountant's allocation must pass the same money checks as a proposal by the investigator."""
    if (not isinstance(links, list) or not links or len(links) > 8
            or any(not isinstance(item, dict) or set(item) != {'source', 'target'}
                   or not all(isinstance(value, str) for value in item.values()) for item in links)):
        raise ValueError('Chọn khoản báo có đã trả cho đơn này.')
    accepted, rejected = checked_links(links, scope, {ref: [note] for ref in scope.records})
    if rejected or not accepted:
        raise ValueError(_REASON.get(rejected[0]['reason'] if rejected else '', 'Khoản đã chọn không thuộc hồ sơ này.'))
    return accepted


def _rewrite(scope, ctx, note, answer, cause, lessons, earlier, llm, mode) -> dict | None:
    refs = {value for item in answer for link in item['links'] for value in link.values()}
    rows = case_file(scope, scope.people)
    result = run_agent(load_prompt('lesson', 3), merchant_id=scope.case.merchant_id, context=dict(
        merchant_id=scope.case.merchant_id, typed=scope.people.text(note),
        answer=[link for item in answer for link in item['links']], **({'cause': cause} if cause else {}),
        **({'earlier': earlier} if earlier else {}),
        case_file={ref: row for ref, row in rows.items() if ref in refs or ref.startswith('sales_orders:')},
        lessons=lessons), schema=_SCHEMA, fallback=lambda reason: {},
        llm=llm, mode=mode, known_pii=snapshot_pii(scope, ctx.snapshot), timeout=40)
    return result.payload if result.source == 'ai' else None


def _reader(subject, statement, llm, as_of, mode):
    """An investigator that knows only this lesson. A separate store keeps the trial out of the shop."""
    from backend.knowledge import api as knowledge

    def read(ctx, release, case_key):
        trial, mid = InMemoryZoneStore(), ctx.merchant_id
        item = knowledge.submit_candidate(trial, mid, dict(subject=subject, statement=statement,
                                                           source_refs=['trial:lesson@1']), 'trial')
        knowledge.confirm(trial, Principal('trial', 'trial', {mid: 'accountant'}, explicit=True), item.item_id,
                          item.version, merchant_id=mid)
        return run_investigation(trial, ctx, release, case_key, llm, as_of, mode=mode, force=True, try_without=False)

    return read


def _replay(read, ctx, release, case_key, answer) -> str:
    """Give the investigator the solved case again with only this lesson."""
    for _ in range(2):  # An unanswered check says nothing about the lesson, so ask once more.
        report = read(ctx, release, case_key)
        if report.source == 'ai':
            break
    else:
        return 'unchecked'
    found = pairs(report.trace.get('proposed_links', ()))
    return 'solved' if found == pairs(answer) else 'still_open' if not found else 'different'


def teach(store: ZoneStore, ctx: EvaluationContext, release: FinancialStateRelease, case_key: str,
          principal: Principal, llm: LLM | None, as_of, *, note: str, links: list[dict] | None = None, reach: str = 'shop',
          mode: str | None = None) -> dict:
    """Return the outcome of one lesson. Only a tested lesson is stored, and it waits for a named confirmation."""
    from backend.knowledge import api as knowledge
    mid = ctx.merchant_id
    if require(principal, mid, 'dispose') != 'accountant' or not principal.explicit:
        raise PermissionError('a named accountant must teach the lesson')
    if not isinstance(note, str) or not MIN_NOTE <= len(note.strip()) <= MAX_NOTE:
        raise ValueError(f'Ghi dấu hiệu giúp bạn nhận ra, từ {MIN_NOTE} đến {MAX_NOTE} ký tự.')
    if reach not in SCOPES:
        raise ValueError('unknown lesson scope')
    mode = ai_mode() if mode is None else mode
    scope = CaseScope(ctx, release, case_key)
    scope.widen()
    # Without an allocation the lesson explains a cause the accountant corrected or rejected on this release.
    review = None if links else get_disposition(store, mid, case_key)
    if not links and (review is None or review.disposition == 'confirmed'):
        raise ValueError('Chọn khoản báo có đã trả cho đơn này.')
    answer = _answer(scope, links, note.strip()) if links else []
    cause = review and dict(engine=scope.case.primary_code, accountant=review.corrected_code or 'rejected')
    subject = knowledge.case_subject(ctx, release, case_key)
    if not subject:
        raise KeyError('case not found')
    if reach == 'shop':
        subject = {'code': subject['code']}
    current = get_report(store, mid, case_key)
    if (answer and current and current.release_id == release.release_id and current.source == 'ai'
            and pairs(current.trace.get('proposed_links', ())) == pairs(answer)):
        return dict(status='already_solved')
    known = {item['item_id']: item['statement'] for item in knowledge.current_knowledge(
        store, mid, knowledge.case_subject(ctx, release, case_key), as_of, 20) if item['tier'] == 'verified'}
    earlier = None
    if answer and current and current.release_id == release.release_id and current.source == 'ai':
        tried = current.trace.get('proposed_links', ())
        earlier = dict(did='matched other records' if tried else 'left the money open',
                       reasoning=current.explanation.get('accountant', '')[:900])
    draft = _rewrite(scope, ctx, note.strip(), answer, cause, known, earlier, llm, mode)
    if draft and not draft['usable']:
        ask = draft['ask'].strip()
        return dict(status='needs_sign', ask=ask if ask and not one_case_only(ask) else ASK)
    statement = draft['statement'].strip() if draft else note.strip()
    if draft and not _signs_exist(statement, note, scope):
        statement = note.strip()  # The rewrite named a sign nobody wrote. The accountant's own words are safer.
    if not statement or one_case_only(statement):
        return dict(status='needs_sign', ask=ASK)
    for status, name in (('duplicate', 'same_as'), ('conflict', 'conflicts_with')):
        if draft and draft[name] in known:
            return dict(status=status, statement=statement,
                        existing=dict(item_id=draft[name], statement=known[draft[name]]))
    check = _replay(_reader(subject, statement, llm, as_of, mode), ctx, release, case_key, answer) if draft and answer else 'unchecked'
    if check in ('still_open', 'different'):
        return dict(status='not_helpful', statement=statement, check=check)
    if answer and check != 'solved':
        # A lesson that chooses where money goes is kept only after it has worked once.
        return dict(status='not_tested', statement=statement, check=check)
    with store.transaction(mid):
        item = knowledge.submit_candidate(store, mid, dict(
            subject=subject, statement=statement, source_refs=[f'lesson:{case_key}@{release.release_id}']),
            principal.account_id)
        record_audit(store, mid, principal, 'LessonTaught', case_key, dict(
            item_id=item.item_id, check=check, rewritten=bool(draft), release_id=release.release_id,
            links=[link for group in answer for link in group['links']]))
    return dict(status='ready', check=check, missed=draft['missed'].strip() if draft and earlier else '',
                item=item.to_dict())
