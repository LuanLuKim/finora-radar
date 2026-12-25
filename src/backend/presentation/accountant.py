"""Accountant UI projections of the pinned financial and workflow state."""
from types import SimpleNamespace

from backend.agents.pii import mask_pii, pii_values
from backend.contracts import ResolutionProposal
from backend.financial_intelligence.matching import CAPTURE_OK
from backend.governance import agreements, decision_review
from backend.governance.approval import approval_requirement
from backend.governance.evidence import (HOLDS, finding_review, human_review, needs_confirmation, review_state,
                                         stale as evidence_stale, unbound)
from backend.investigation.api import get_report
from backend.investigation.case_file import PERSON
from backend.investigation.human import DISPOSITION_KIND, finding_basis, get_disposition
from backend.investigation.lesson import options as lesson_options
from backend.investigation.remittance import scan_cod
from backend.investigation.scope import CaseScope
from backend.investigation.tools import snapshot_pii
from backend.knowledge import api as knowledge
from backend.resolution import api as resolution
from backend.resolution.daily_work import KIND as WORK_KIND

from .journey import OrderBook, case_detail
from .evidence import evidence_for
from .plain import FIELD_VI, METHOD_VI, cause_name, humanize, knowledge_view, partner_name
from .view_model import FINDING_VI, transfer_title
from .review_basis import review_basis


def alert_view(alert, causes=None):
    fields = alert.to_dict()
    metric, subject, causes = fields['metric'], fields['subject'], causes or {}
    about = ' · '.join(x for x in (
        cause_name(subject['code'], causes) if subject.get('code') else None,
        partner_name(subject['responsible_party']) if subject.get('responsible_party') else None,
        subject.get('case_key')) if x)
    if alert.type == 'channel_concentration':
        channel = subject.get('channel')
        title = f'Nhiều đơn có vấn đề ở kênh {METHOD_VI.get(channel, channel)}'
        summary = (f"{metric['exception_orders']}/{metric['orders']} đơn của kênh này có vấn đề, "
                   f"trong khi cả cửa hàng là {metric['merchant_rate']:.0%}.")
    else:
        title = ('Vấn đề lặp lại' if alert.type == 'recurring' else 'Vấn đề cần làm trước') + (f' · {about}' if about else '')
        summary = f"{len(fields['case_keys'])} hồ sơ liên quan."
        if alert.type == 'recurring' and metric.get('amount_vnd') is not None:
            amount = f"{metric['amount_vnd']:,}".replace(',', '.')
            summary = f"{metric.get('case_count', len(fields['case_keys']))} sự cố · " + summary
            if metric.get('batch_ids'):
                summary += ' Lô ' + ', '.join(metric['batch_ids']) + '.'
            summary += f" Giá trị cần kiểm tra {amount} đ. " + ', '.join(fields['case_keys'][:4])
            if len(fields['case_keys']) > 4:
                summary += '…'
    names = ('alert_id', 'merchant_id', 'type', 'subject', 'case_keys', 'metric', 'threshold',
             'created_at', 'escalated_to_owner_by')
    return {**{name: fields[name] for name in names}, 'title': title, 'summary': summary}


def case_row(ctx, release, row, findings=None, book=None):
    if row.get('current_financial'):
        row = {**row, **row['current_financial']}
    ref = row['case_ref']
    if findings is None:
        findings = {finding.finding_key: finding for finding in release.findings}
    hit = next((findings[key] for key in ref['finding_keys'] if key in findings and
                findings[key].code == ref['primary_code']), None)
    order = next((record for record in ctx.snapshot.records('sales_orders') if record.key in row['order_ids']), None)
    party = next((item.counterparty for item in release.obligations if item.obligation_id in ref['obligation_ids']
                  and item.kind != 'watch'), None)
    if order and (party is None or ref['customer_money'] or ref['money_state'] == 'in_transit'):
        known = ref['customer_money'] or ref['money_state'] == 'in_transit'
        party = (book or OrderBook(ctx, release)).payment_provider(order.key) or ('Bộ phận thanh toán' if known else None)
    fields = {key: value for key, value in ref.items() if key not in ('finding_keys', 'obligation_ids')}
    penalties = [f.exposure_vnd for f in findings.values() if f.scope_type == 'order'
                 and f.scope_id == ref['case_key'] and f.code == 'PAYOUT_NETTING' and (f.exposure_vnd or 0) > 0]
    if penalties:
        fields['penalty_vnd'] = sum(penalties)
    root = ctx.policy.root_causes.get(ref['primary_code'])
    title = cause_name(ref['primary_code'], ctx.policy.root_causes) if root else None
    if ref['case_key'].startswith('BATCH-'):
        title = 'Lô ' + ref['case_key'][6:] + ' chưa khớp'
    elif ref['primary_code'] in {'ENG_PAYOUT_REVERSAL', 'ENG_CASH_DRAWER_EXCESS', 'ENG_UNEXPLAINED_RESIDUAL',
                                 'ENG_AMBIGUOUS_MATCH', 'ENG_BOOKS_MISMATCH'}:
        title = {'ENG_AMBIGUOUS_MATCH': transfer_title(getattr(hit, 'rule_id', None)),
                 'ENG_BOOKS_MISMATCH': 'Bút toán lệch chứng từ',
                 'ENG_PAYOUT_REVERSAL': 'Tiền quyết toán đã bị đảo',
                 'ENG_CASH_DRAWER_EXCESS': 'Thừa tiền cuối ca',
                 'ENG_UNEXPLAINED_RESIDUAL': 'Chênh lệch chưa rõ nguyên nhân'}[ref['primary_code']]
    balance = next((o.refund_balance for o in release.orders if o.order_id == ref['case_key']), None)
    if balance:
        fields['refund_balance'] = {k: balance[k] for k in ('status', 'original_vnd', 'settled_vnd', 'pending_vnd',
                                                           'remaining_vnd', 'max_new_request_vnd')}
        if ref['primary_code'] == 'DUPLICATE_CAPTURE' and order and book and len(book._payments(order.key)) > 2:
            title = 'Thu thừa sau khi khách đã trả đủ'
        if balance.get('pending_vnd'):
            title = 'Đang chờ kết quả hoàn tiền'
        elif balance['status'] == 'settled' and row['status'] == 'resolved' and ref['customer_money']:
            title = 'Đã hoàn đủ cho khách'
            fields['amount_at_stake_vnd'] = 0
            fields['release_id'] = release.release_id
    if hit and hit.scope_type == 'settlement':
        fields['batch'] = {k: hit.details.get(k) for k in ('lines_vnd', 'header_vnd', 'bank_vnd')}
        fields['batch']['gaps'] = [dict(stage=f.details['stage'], amount_vnd=f.exposure_vnd)
                                   for f in findings.values() if f.scope_type == 'settlement'
                                   and f.scope_id == hit.scope_id and 'stage' in f.details]
    summary = FINDING_VI.get(hit.rule_id, hit.summary) if hit else 'Theo dõi trạng thái theo chứng từ tại ngày chốt.'
    if balance and balance.get('status') == 'unverified':
        linked = {str(link.source) for link in release.links if link.status == 'confirmed'
                  and link.relation in {'refund->payment', 'refund->refund'}}
        unlinked = sorted({source for fk in ref['finding_keys'] if fk in findings
                           for source in findings[fk].evidence if source.startswith('refunds:') and source not in linked})
        if unlinked:
            fields.update(unlinked_refunds=unlinked, evidence_hold=True)
            title = 'Xác minh mã hoàn chưa gắn với lần thu'
            summary = 'Yêu cầu cổng xác nhận mã giao dịch gốc của từng biên nhận. Chưa thể đề nghị hoàn thêm.'
    if hit and hit.code == 'FEE_OVERCHARGE' and hit.verification_status == 'assumed':
        title = 'Cần xác minh loại thẻ trước khi đòi phí'
        summary = ' '.join(hit.assumptions)
    if ref['primary_code'] == 'COD_NOT_REMITTED':
        check = scan_cod(ctx, release, hit) if hit else {}
        if check.get('blocked'):
            fields['evidence_hold'] = True
            title = 'Cần khớp lô thu hộ'
            summary = 'Có chứng từ có thể liên quan. Chưa đủ căn cứ yêu cầu hãng chuyển lại tiền.'
        if check.get('reported'):
            fields['reported_remittance'] = True
            title = 'Hãng báo đã chuyển COD, chờ khớp sao kê'
            summary = 'Đối chiếu mã lô và biên nhận chuyển tiền với báo có ngân hàng để tránh thu trùng.'
    if ref['primary_code'] == 'ENG_BATCH_BANK_GAP' and not ref['case_key'].startswith('BATCH-'):
        title = 'Còn chênh lệch giữa lô và sao kê'
        summary = 'Đối chiếu phần còn thiếu ở cấp lô. Chưa phân bổ thêm cho từng đơn.'
    if row.get('check_and_close'):
        title = 'Chờ chứng từ để đóng hồ sơ'
        summary = ('Chứng từ mới không còn ghi nhận khoản cần xử lý. '
                   'Đối chiếu với bên đã nhận bàn giao trước khi kết thúc hồ sơ.')
        fields['amount_at_stake_vnd'] = 0
    outcome = row.get('outcome') or {}
    if row['status'] == 'resolved' and outcome.get('release_id') and outcome.get('evidence_refs'):
        origin = outcome.get('origin_code', ref['primary_code'])
        fields.update(amount_at_stake_vnd=0, release_id=outcome['release_id'])
        if ref['case_key'].startswith('BATCH-'):
            title = 'Lô ' + ref['case_key'][6:] + ' đã khớp sao kê'
            fields.update(money_state='received', evidence_hold=False)
            summary = 'Số tiền trên lô đã khớp với các dòng ghi Có.'
        elif origin == 'COD_NOT_REMITTED':
            title = 'Đã khớp tiền thu hộ'
            fields.update(money_state='received', evidence_hold=False, cod_cleared=True)
            summary = 'Đã đối chiếu đủ tiền thu hộ với ghi Có.'
    closed = row['status'] in ('resolved', 'no_action')
    return dict(fields, status=row['status'], deadline=None if closed else row['deadline'], order_ids=row['order_ids'],
                recheck_on=None if closed else row.get('recheck_on'), follow_up_owner=row.get('follow_up_owner'),
                title=title or ref['primary_code'].replace('_', ' ').capitalize(),
                summary=summary,
                partner=party or (order.get('channel_code') if order else None))


def approvers_required(case, proposal=None):
    """Số người duyệt theo C05/C06; trước khi có đề xuất thì dự báo cùng một luật."""
    if proposal:
        return proposal['approval_requirement']['approvers_required']
    if follow_up(case):
        return 0
    subject = SimpleNamespace(recoverable_vnd=case['amount_at_stake_vnd'] or 0, involves_books=case['involves_books'],
                              action_kind='claim')
    return approval_requirement(subject)['approvers_required']


def follow_up(case):
    return (case['money_state'] == 'in_transit' or case['status'] in ('watching', 'resolved', 'no_action')
            or bool((case.get('refund_balance') or {}).get('pending_vnd')))


def remind(store, ctx, row, case):
    """A silent partner is work again on the reminder day. The case and its handoff stay as they are."""
    due = resolution.reminder_due(store, row, ctx)
    if due:
        case.update(reminder_due_on=due.isoformat(), title='Nhắc đối tác · ' + case['title'],
                    summary='Đối tác chưa phản hồi từ lần bàn giao gần nhất. Nhắc lại, không gửi yêu cầu mới.')


def queue_row(store, ctx, release, row, findings, book=None, *, reviews=None, terms=None):
    case = case_row(ctx, release, row, findings, book)
    version = row.get('proposal_version')
    proposal = store.get('Z5', 'proposal', release.merchant_id, case['case_key'], version) if version else None
    name = partner_name(case['partner']) if case['partner'] else None
    group = 'follow' if follow_up(case) else f"{case['primary_code']}|{case['partner'] or ''}"
    signal = reviews.get(case['case_key'], {}) if reviews is not None else human_review(
        store, release.merchant_id, case['case_key'])
    if row['status'] in ('resolved', 'no_action'):
        proposal = None
    elif signal.get('status') in HOLDS:
        case.update(evidence_hold=True, title='Cần đối chiếu lại chứng từ',
                    summary='Đối chiếu ý kiến kế toán với chứng từ gốc trước khi xử lý.')
    if proposal and row['status'] in ('approved', 'awaiting_approval', 'awaiting_confirmation', 'proposed'):
        if (proposal['release_id'] != release.release_id or signal != proposal.get('human_review', {})
                or unbound(proposal)):
            case.update(status='reopened', deadline=None)
            proposal = None
        elif agreements.stale(store, release.merchant_id, proposal, rows=terms):
            case.update(policy_stale=True, title='Điều khoản đã đổi · ' + case['title'],
                        summary=agreements.STALE, deadline=None)
        elif (decision_review.for_display(proposal) or {}).get('blocking'):
            case['review_blocked'] = True
    remind(store, ctx, row, case)
    if (case.get('reported_remittance') or (proposal or {}).get('action_kind') == 'request_data'
            or case.get('reminder_due_on') or case.get('evidence_hold') or case.get('policy_stale') or case.get('review_blocked')
            or row.get('check_and_close')):
        group = 'check|' + case['case_key']
    return dict(case, partner_name=name, group=group, approvers_required=approvers_required(case, proposal))


def workspace(store, ctx, release):
    mid = release.merchant_id
    findings = {finding.finding_key: finding for finding in release.findings}
    book = OrderBook(ctx, release)
    rows = resolution.queue(store, mid, include_closed=True)
    reviews = {item['key']: review_state(item) for item in store.list('Z4b', 'HumanDisposition', mid)}
    terms = agreements.records(store, mid)
    def project(row):
        return queue_row(store, ctx, release, row, findings, book, reviews=reviews, terms=terms)

    return dict(merchant_id=mid, release_id=release.release_id, as_of=ctx.as_of.date().isoformat(),
                queue=[project(row) for row in rows if row['status'] != 'resolved'],
                closed=[project(row) for row in rows if row['status'] == 'resolved'],
                alerts=[alert_view(alert, ctx.policy.root_causes)
                        for alert in knowledge.list_alerts(store, mid, ctx.as_of)])


def _fallback_note(proposal):
    """Only disclose a known reason, never raw model output, tool input or transport details."""
    if proposal.get('source') != 'fallback':
        return None
    reason = (proposal.get('trace') or {}).get('stop_reason')
    return {
        'invalid_option_id': 'Mã phương án AI trả về không khớp với bất kỳ lựa chọn nào của hồ sơ hiện tại.',
        'invalid_citation': 'AI dẫn một nguồn chưa được xác nhận cho hồ sơ này.',
        'option_facts_mismatch': 'Hành động, số tiền hoặc căn cứ AI nêu chưa khớp lựa chọn đã kiểm tra.',
        'timeout': 'AI chưa trả lời trong thời gian cho phép.',
        'model_or_tool_unavailable': 'Chưa kết nối được mô hình hoặc công cụ hỗ trợ.',
        'model_unavailable': 'Mô hình chưa sẵn sàng.',
        'disabled': 'Chế độ tạo đề xuất bằng AI đang tắt.',
    }.get(reason, 'Chưa có câu trả lời AI hợp lệ cho hồ sơ này.')


def proposal_history(store, mid, key, *, active_version=None):
    """Historical facts only. Do not re-expose obsolete drafts or approval controls."""
    result = []
    for entry in reversed(store.history('Z5', 'proposal', mid, key)):
        plan = entry['payload']
        version = entry['version']
        if version == active_version or plan.get('case_key') != key or plan.get('version') != version:
            continue
        records = store.get('Z9', 'approvals', mid, f'{version}:{key}') or {}
        decisions = []
        for item in records.get('records', ()):
            if item['proposal_version'] == version and item['proposal_id'] == plan['proposal_id']:
                decisions.append(dict(actor=item['actor'], name=item.get('actor_name') or item['actor'],
                                      at=item['at'], decision=item['decision'],
                                      note=item.get('note') if item['decision'] == 'reject' else None))
        result.append(dict(version=version, release_id=plan['release_id'], action_kind=plan['action_kind'],
                           source=plan.get('source'), amount_vnd=plan['recoverable_vnd'], decisions=decisions,
                           review_basis=review_basis(store, mid, plan) if decisions else None,
                           evidence_refs=plan.get('evidence_refs', []), policy_sources=plan.get('policy_sources', [])))
    return result


def payment_roles(book, key):
    """Label only linked successful payments. The engine alone allocates excess."""
    order = book.states.get(key)
    balance = order.refund_balance if order else None
    if not balance or balance.get('status') == 'unverified':
        return []
    allocations = {part['payment_id']: part for part in balance.get('refund_allocations', ())}
    if not allocations:
        return []
    charges = []
    for pay in book._payments(key):
        if pay.get('status') not in CAPTURE_OK:
            continue
        allocation = allocations.get(pay.key, {})
        charges.append(dict(payment_id=pay.key, provider_txn_id=pay.get('provider_txn_id'),
                            excess_vnd=allocation.get('original_vnd', 0),
                            remaining_vnd=allocation.get('remaining_vnd', 0)))
    return charges


def named_people(ctx, report, principal):
    """Who each label stands for, read from the shop's own records at view time.

    Only this shop's accountant gets names. They are never stored with the report, exported or sent to a model.
    """
    if not report or principal.roles.get(ctx.merchant_id) != 'accountant':
        return []
    records = {row.ref.short(): row for name in PERSON for row in ctx.snapshot.records(name)
               if row.merchant_id == ctx.merchant_id}
    result = []
    for row in (report.get('trace') or {}).get('people', ()):
        name = next((records[ref].get(PERSON[records[ref].collection]) for ref in row['refs'] if ref in records), None)
        if name:
            result.append(dict(label=row['label'], name=name, refs=row['refs']))
    return result


def teach_options(ctx, release, key, principal):
    """What an accountant may join by hand when a transfer case stays open. Never exported or sent to a model."""
    if principal.roles.get(ctx.merchant_id) != 'accountant':
        return {}
    try:
        return lesson_options(CaseScope(ctx, release, key))
    except KeyError:
        return {}


def dossier(store, ctx, release, key, principal):
    mid = release.merchant_id
    row = resolution.get_case(store, mid, key, principal, ctx=ctx, release=release)
    if not row:
        raise KeyError(key)
    try:
        scope = CaseScope(ctx, release, key)
    except KeyError:
        scope = None
    report = get_report(store, mid, key)
    disposition = get_disposition(store, mid, key)
    review_state = human_review(store, mid, key)
    confirmation = finding_review(store.get_entry('Z4b', DISPOSITION_KIND, mid, key),
                                  finding_basis(ctx, release, scope.case) if scope else None, row.get('refused_at'))
    superseded = bool(row['proposal'] and (row.get('refused_at') and row['status'] == 'reopened'
                      or row['proposal']['release_id'] != release.release_id
                      or evidence_stale(store, mid, row['proposal']) or unbound(row['proposal']))
                      and row['status'] in ('open', 'proposed', 'reopened', 'rejected', 'approved',
                                            'awaiting_confirmation', 'awaiting_approval'))
    prior = None
    if superseded:
        prior = dict(version=row['proposal']['version'], amount_vnd=row['proposal']['recoverable_vnd'])
        row = dict(row, status='reopened', proposal=None, approvals=[])
    closed = row['status'] in ('resolved', 'no_action')
    monitoring = row['status'] in ('sent_simulated', 'handed_off', 'awaiting_response', 'watching')
    if closed or (monitoring and row['proposal'] and row['proposal']['release_id'] != release.release_id):
        row = dict(row, proposal=None)
        report = None
    confirmation['required'] = bool(row['proposal'] and needs_confirmation(row['proposal']))
    proposal = ResolutionProposal.from_dict(row['proposal']).to_dict() if row['proposal'] else None
    if proposal is not None:
        review = decision_review.for_display(row['proposal'], store=store, merchant_id=mid)
        proposal['review_basis'] = review_basis(store, mid, row['proposal'])
        if note := _fallback_note(row['proposal']):
            proposal['fallback_note'] = note
        proposal.update(decision_review=review, policy_stale=agreements.STALE in (review or {}).get('reasons', []),
                        release_id=row['proposal']['release_id'], revised_by=row['proposal'].get('revised_by'),
                        board=row['proposal'].get('board'), workflow_owner=row['proposal'].get('workflow_owner'),
                        board_status=row['proposal'].get('trace', {}).get('board.v1'),
                        advisory_sections=row['proposal'].get('advisory_sections', []),
                        rejected_vi=row['proposal'].get('rejected_vi', []),
                        checklist_additions_vi=row['proposal'].get('checklist_additions_vi', []),
                        deadline=row['proposal'].get('deadline'), deadline_basis=row['proposal'].get('deadline_basis'),
                        narrative=row['proposal'].get('trace', {}).get('narrative', {}))
        if proposal['policy_stale']:
            proposal.update(draft_package=None, rationale=agreements.STALE, advisory_sections=[],
                            rejected_vi=[], checklist_additions_vi=[], evidence_checklist=[], deadline=None)
    book = OrderBook(ctx, release)
    case = case_row(ctx, release, row, book=book)
    cod = scope.cod_checks.get(key) if scope else None
    if not closed and review_state.get('status') in HOLDS:
        case.update(evidence_hold=True, title='Cần đối chiếu lại chứng từ',
                    summary='Kế toán đã báo có thông tin trái chiều. Tạm dừng yêu cầu thanh toán.')
    if (proposal or {}).get('policy_stale'):
        case.update(evidence_hold=True, deadline=None)
    if proposal and proposal['action_kind'] == 'request_data':
        proposal.update(amount_label='Chỉ yêu cầu xác minh, chưa yêu cầu thanh toán',
                        amount_under_review_vnd=case['amount_at_stake_vnd'])
    if (not closed and case['primary_code'] == 'COD_NOT_REMITTED' and not cod and key in book.states
            and book.states[key].money_state == 'received' and not row['handoff']):
        # An old direct link may outlive the open exception. Preserve history,
        # and show the current receipt without offering an obsolete claim.
        case.update(title='Đã khớp tiền thu hộ', money_state='received', amount_at_stake_vnd=0,
                    evidence_hold=False, cod_cleared=True, release_id=release.release_id,
                    summary='Đã khớp khoản tiền của đơn với bảng kê và báo có ngân hàng.')
        proposal = None
    case['partner_name'] = partner_name(case['partner']) if case['partner'] else None
    case.update(store_name=book.shop, as_of=ctx.as_of.date().isoformat())
    if not closed:
        remind(store, ctx, row, case)
    if case.get('refund_balance'):
        case['payment_roles'] = payment_roles(book, key)
    detail = case_detail(book, release, case, proposal)
    degraded = []
    similar = knowledge.find_similar_cases(store, mid, key, ctx.as_of, 5, degraded=degraded)
    subject = knowledge.case_subject(ctx, release, key)
    items = knowledge.current_knowledge(store, mid, subject, ctx.as_of, 5, degraded=degraded) if subject else []
    trace = [step.to_dict() for step in scope.trace] if scope else []
    refs = dict.fromkeys(ref for step in trace for ref in step['source_refs'])
    refs.update(dict.fromkeys(case.get('unlinked_refunds', ())))
    refs.update(dict.fromkeys(row.get('progress_sources', {}).get('refund_refs', ())))
    for update in row['progress']:
        refs.update(dict.fromkeys(update.get('source_refs', ())))
    refs.update(dict.fromkeys(ref for ref in (row.get('outcome') or {}).get('evidence_refs', ()) if ref in book.records))
    if cod:
        refs.update(dict.fromkeys(cod['source_refs']))
    if report and report.release_id == release.release_id:
        refs.update(dict.fromkeys(ref for group in report.trace.get('proposed_links', ()) for item in group['links']
                                  for ref in (item['source'], item['target'], item['order'])))
        refs.update(dict.fromkeys(ref for way in (report.trace.get('settling') or {}).get('ways', ())
                                  for ref in (*(item for pair in way['pairs'] for item in pair), *way['orders'])))
        refs.update(dict.fromkeys(ref for ref in (report.trace.get('double_charge') or {}).get('refs', ()) if ref in book.records))
        refs.update(dict.fromkeys(pair[side] for trial in report.trace.get('simulations', {}).values()
                                  for pair in trial['pairs'] for side in ('source', 'target')
                                  if pair[side] in book.records))
    for info in detail['orders']:
        for step in book.traces.get(info['order_id'], ()):
            refs.update(dict.fromkeys(step.source_refs))
    for item in (proposal or {}).get('advisory_sections', ()):
        for ref in item.get('refs', ()):
            if ref in book.records:
                refs[ref] = None
    evidence = {ref: evidence_for(book, ref) for ref in refs}
    active = proposal['version'] if proposal and row['status'] != 'rejected' else None
    history = proposal_history(store, mid, key, active_version=active) if active != 1 else []
    assignment = store.get('Z6', WORK_KIND, mid, key)
    payload = dict(case=case, trace=trace, prior_proposal=prior, knowledge_status='knowledge_unavailable' if degraded else 'ok',
                   proposal_history=history, assignment=assignment,
                   cod_review=cod, report=report.to_dict() if report and
                   report.release_id == release.release_id else None,
                   human_disposition=disposition.to_dict() if disposition else None, human_review=review_state,
                   confirmation=confirmation,
                   cause_options=[dict(code=code, name=cause_name(code, ctx.policy.root_causes))
                                  for code in ctx.policy.root_causes if code != 'NONE'],
                   knowledge=[knowledge_view(item, ctx.policy.root_causes) for item in items], similar_cases=[item.to_dict() for item in similar], proposal=proposal,
                   approvals=row['approvals'], status=row['status'], handoff=row['handoff'],
                   progress=row['progress'], progress_sources=row.get('progress_sources'),
                   outcome=row['outcome'], evidence=evidence,
                   approvers_required=approvers_required(case, proposal), **detail)
    # A closed case may no longer have a CaseScope. Its retained history
    # still needs the same protection for buyer names in free-text notes.
    known = snapshot_pii(scope, ctx.snapshot) if scope else pii_values([r.fields for r in book.records.values()])
    masked = mask_pii(payload, known_values=known, authored='scan')
    if assignment:
        # WorkAssignment.recipient is a validated accountant account, not a delivery address.
        masked['assignment'].update(recipient=assignment['recipient'], recipient_name=assignment['recipient_name'])
    return _readable(masked, ctx.policy.root_causes)


def _readable(payload, causes):
    """Đổi mã máy trong phần người đọc của hồ sơ; mã dùng để thao tác giữ nguyên."""
    def say(value):
        return humanize(value, causes)

    proposal, report = payload['proposal'], payload['report']
    if proposal:
        proposal['advisory_sections'] = [
            dict(title=say(item['title']), body=say(item['body']),
                 refs=[ref for ref in item.get('refs', []) if ref in payload['evidence']])
            for item in proposal.get('advisory_sections', [])]
        proposal['evidence_checklist'] = [FIELD_VI.get(name, name) for name in proposal['evidence_checklist']]
        proposal['rationale'] = say(proposal['rationale'])
        proposal['checklist_additions_vi'] = [say(value) for value in proposal['checklist_additions_vi']]
        proposal['rejected_vi'] = [dict(row, reason_vi=say(row.get('reason_vi'))) for row in proposal['rejected_vi']]
        if proposal['draft_package']:
            proposal['draft_package'] = {key: say(value) for key, value in proposal['draft_package'].items()}
    if report:
        report['explanation'] = {key: say(value) for key, value in (report['explanation'] or {}).items()}
        report['claims'] = [dict(row, statement=say(row['statement'])) for row in report['claims']]
        report['missing_data'] = [dict(row, what=say(row['what']), holder=say(row['holder']))
                                  for row in report['missing_data']]
        report['questions_for_accountant'] = [say(value) for value in report['questions_for_accountant']
                                              if value != '[redacted]']
    return payload


def current_case(store, ctx, release, key, principal):
    """Hồ sơ rút gọn cho ghi chú và chỉnh sửa biểu mẫu."""
    row = resolution.get_case(store, release.merchant_id, key, principal)
    if not row:
        raise KeyError(key)
    case = case_row(ctx, release, row)
    return dict(case_detail(OrderBook(ctx, release), release, case, row['proposal']), case=case,
                proposal=row['proposal'])
