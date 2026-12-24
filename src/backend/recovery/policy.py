"""Apply C12 descriptors without promoting policy hints to financial facts."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from backend.data_integration.models import Record
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import Finding, Obligation
from backend.policy_engine.service import recovery_procedures
from backend.policy_engine.projections import (ActionSpec, allowed_actions, deadline_at_risk, investigation_playbook,
                                               policy_day as _day, response_deadline)
from backend.resolution.queries import REFUND

from .actions import Action, Basis, Option, eligible_options, obligation_groups, permitted
from .checks import unique_options
from .context import RecoveryContext

# R13.3: the right to claim these deductions lapses. Late COD and late payouts stay owed without a window.
_WINDOWED = frozenset({'FEE_OVERCHARGE', 'SHIPPING_OMITTED', 'PAYOUT_NETTING'})


def _action(spec: ActionSpec) -> Action:
    return Action(spec.action_code, spec.action_kind, spec.family, spec.amount_basis, spec.involves_books)


def _basis(kind: str) -> Basis:
    return 'gross' if kind in {'refund_customer', 'collect_from_customer'} else 'net'


def _steps(playbook: dict | None, action_code: str) -> tuple[dict, ...]:
    return tuple(dict(step) for step in playbook['steps'] if step['action_code'] == action_code) if playbook else ()


def _prerequisites(code: str, action: Action, context: RecoveryContext, findings: tuple[Finding, ...],
                   records: tuple[Record, ...], obligations: tuple[Obligation, ...]) -> bool:
    if action.kind == 'request_data':
        return True
    if not records or not findings:
        return False
    if code in {'COD_NOT_REMITTED', 'SETTLEMENT_LATE'}:
        if not all((due := _day(finding.details.get('due_with_grace'))) is not None and due < context.cut.date()
                   for finding in findings):
            return False
        codes = {finding.code for finding in context.findings}
        if codes & {'PROVIDER_HOLD', 'IN_TRANSIT', 'CHARGEBACK', 'PAYOUT_NETTING', 'DUPLICATE_CAPTURE',
                    'CANCEL_NOT_REFUNDED', 'TRANSFER_UNMATCHED', 'ORDER_MAPPING_ERROR'}:
            return False
    if code == 'COD_NOT_REMITTED':
        return all(any(row.collection == 'cod_shipments' and row.get('order_id') == finding.scope_id
                       and row.get('carrier') == obligations[0].counterparty and row.get('tracking_no')
                       and row.get('delivered_at') and row.get('cod_amount_vnd', 0) > 0 for row in records)
                   for finding in findings)
    if code in {'PAYOUT_NETTING', 'CHARGEBACK'} and any(
            day is not None and day < context.cut.date()
            for day, _ in (response_deadline((finding,)) for finding in findings)):
        return False
    if code == 'CHARGEBACK':
        return any(row.collection == 'bank_statement' for row in records)
    return True


def options_for(ctx: EvaluationContext, context: RecoveryContext, blocked: set[tuple[str, str]], *,
                dataset: str | Path | None = None, procedures=None, policy_paths=(), human_review=None) -> list[Option]:
    """Intersect S08 instructions with the current C02 obligations and open actions."""
    case = context.ref
    if procedures is None:
        procedures = recovery_procedures(ctx, [f.code for f in context.findings], dataset)
    get_action, actions_for = allowed_actions(procedures)
    playbooks = procedures['playbooks']
    partners = {(p['provider'], p['method']): p for p in procedures['partners']}
    available_refs = {ref for item in context.findings for ref in item.evidence}
    scoped_records = {f'{row.collection}:{row.key}': row for rows in ctx.snapshot.collections.values() for row in rows
                      if (row.merchant_id == case.merchant_id or row.merchant_id is None)
                      and f'{row.collection}:{row.key}' in available_refs}
    team = next((f.default_owner for f in context.findings if f.code == case.primary_code and f.default_owner),
                'accountant')
    tomorrow = ctx.policy.calendar.add_business_days(context.cut.date(), 1)
    reported = [check for check in context.cod_checks if check['blocked']]
    signal = (human_review or {}).get('status')
    if (reported or signal in ('reported_remittance', 'disputed')) and case.money_state != 'in_transit':
        remittance = bool(reported or signal == 'reported_remittance')
        corrected = (human_review or {}).get('corrected_code') if not remittance else None
        cause = investigation_playbook(corrected) if corrected else None
        checklist = ('Mã lô nộp tiền và vận đơn', 'Biên nhận chuyển tiền của hãng', 'Báo có ngân hàng khớp lô'
                     ) if remittance else ('Ý kiến đối chiếu của kế toán', 'Chứng từ gốc và kết quả kiểm tra lại')
        if cause:
            # The accountant named another cause. Ask for the records that would prove it; the money stays as computed.
            checklist += tuple(cause['evidence_checklist'])
            team = cause['responsible_party']
        review = Option(Action('request_evidence', 'request_data', 'evidence_review', 'none', False),
                        recheck_on=tomorrow, checklist=checklist, workflow_owner=team,
                        evidence_refs=tuple(sorted(set(scoped_records).union(
                            ref for check in context.cod_checks for ref in check['source_refs']))),
                        preconditions=('verify_reported_remittance' if remittance else 'verify_human_objection',))
        return [review]
    pending = tuple(item for item in context.obligations if item.status == 'open'
                    and item.kind == 'refund_customer' and item.pending_vnd)
    if pending:
        return [Option(_action(get_action('wait_and_recheck')), pending, recheck_on=tomorrow,
                       checklist=('Mã yêu cầu hoàn đang chờ', 'Kết quả hoàn từ bên thanh toán'),
                       preconditions=('refund_pending',), workflow_owner='accountant')]
    decisions = {path['code']: path['decision'] for path in policy_paths if 'decision' in path}
    applied = {path['code']: path for path in policy_paths if path.get('policy_sources') and 'decision' not in path}
    deadline, tracked = response_deadline(context.findings)
    risk = deadline_at_risk(deadline, context.cut.date(), ctx.policy.calendar, tracked=tracked)
    no_action = _action(get_action('no_action'))
    primary = playbooks.get(case.primary_code)
    review = None
    if tracked and deadline is None and case.primary_code == 'CHARGEBACK':
        notice_dates = [_day(item.details.get('notice_at')) for item in context.findings if item.code == 'CHARGEBACK']
        notice = min((day for day in notice_dates if day is not None), default=None)
        if notice is not None:
            review = ctx.policy.calendar.add_business_days(notice, procedures['notice_review_days'])
    no_action_option = Option(no_action, recheck_on=review, deadline=deadline, deadline_risk=risk,
                              checklist=primary['evidence_checklist'] if primary else (),
                              preconditions=('requires_verified_engine_evidence',))
    if case.money_state == 'in_transit':
        watch = tuple(item for item in context.obligations if item.kind == 'watch')
        wait = Option(_action(get_action('wait_and_recheck')), watch,
                      watch[0].counterparty if len(watch) == 1 else None, context.recheck_on,
                      evidence_refs=tuple(sorted(scoped_records)), workflow_owner=team,
                      checklist=primary['evidence_checklist'] if primary else (),
                      preconditions=primary['preconditions'] if primary else (),
                      steps=_steps(primary, 'wait_and_recheck'))
        # A dated check belongs on the accountant's watch list. no_action hides
        # that date in the queue and would leave the same order looking closed.
        return [wait] if context.recheck_on else [Option(no_action, watch)]

    choices: list[Option] = []
    undated: dict[str, set[str]] = {}
    # A refund handed off before the case reopened must not be requested again.
    sent = tuple(item for item in context.obligations if item.kind == 'refund_customer' and item.status == 'open'
                 and (REFUND, case.case_key) in blocked)
    if case.customer_money and not sent:
        choices.append(Option(Action('review_customer_refund_evidence', 'request_data', 'customer_evidence_review',
                                     'none', False), recheck_on=tomorrow, checklist=('confirmed_customer_capture', 'refund_status',
                                                                'customer_amount_to_return'),
                              preconditions=('resolve_customer_obligation_first',), workflow_owner='accountant'))
    if ('CHARGEBACK' not in applied and any(item.code == 'CHARGEBACK' and response_deadline((item,))[0] is None
                                            for item in context.findings)):
        choices.append(Option(Action('verify_chargeback_deadline', 'request_data', 'chargeback_review', 'none', False),
                              recheck_on=review, deadline_risk=True, workflow_owner='accountant',
                              checklist=('dated_acquirer_notice', 'verified_response_deadline',
                                         'Hạn phản hồi của ngân hàng chưa xác minh — xác nhận hạn với ngân hàng và '
                                         'trình hồ sơ sớm.'),
                              preconditions=('review_deadline_unknown',)))
    channel_by_order = {order.order_id: order.channel_code for order in context.orders}
    rails_by_order = {order.order_id: order.expected.rail_code for order in context.orders}
    for code, kind, obligations in obligation_groups(context):
        playbook = playbooks.get(code)
        if not playbook:
            continue
        finding_keys = {key for obligation in obligations for key in obligation.finding_keys}
        findings = tuple(item for item in context.findings if item.finding_key in finding_keys)
        action_deadline, action_tracked = response_deadline(findings)
        path = applied.get(code)
        decision = decisions.get(code)
        if code == 'PAYOUT_NETTING' and not decision:
            continue  # No ruling means no authority to draft a dispute.
        if decision:
            action_deadline = _day(decision['deadline'])
        elif path and kind in {'collect_from_partner', 'dispute_debit'}:
            if (path.get('agreement_status') == 'conflict' or path.get('deadline_status') == 'conflict'
                    or path.get('deadline_state') == 'past' or path.get('deadline_start_missing')):
                continue
            if path.get('deadline_status') == 'resolved' and path.get('deadline'):
                cutoff = date.fromisoformat(path['deadline'])
                action_deadline, action_tracked = min(action_deadline or cutoff, cutoff), True
            elif code == 'CHARGEBACK' and action_deadline is None:
                continue
        action_risk = (decision['deadline_risk'] if decision else
                       deadline_at_risk(action_deadline, context.cut.date(), ctx.policy.calendar, tracked=action_tracked))
        refs = tuple(sorted({ref for item in findings for ref in item.evidence if ref in scoped_records}))
        if code == 'ORDER_MAPPING_ERROR' and sum(ref.startswith('payments:') for ref in refs) < len(obligations):
            continue
        records = tuple(scoped_records[ref] for ref in refs)
        if code in _WINDOWED and action_deadline is None:
            undated.setdefault(obligations[0].counterparty, set()).update(refs)
            continue
        edges = {(rails_by_order.get(item.scope_id), channel_by_order.get(item.scope_id)) for item in findings}
        party = obligations[0].counterparty
        method_codes = {row.get('method_code') for row in records if row.collection == 'payments'
                        and row.get('provider_code') == party and row.get('method_code')}
        if code == 'COD_NOT_REMITTED':
            method_codes = {'COD'}
        profile = partners.get((party, next(iter(method_codes)))) if len(method_codes) == 1 else None
        for spec in actions_for(code):
            # A request for evidence is case-scoped. Never bind it to a payable obligation.
            if decision and (spec.action_code not in decision['allowed_actions'] or spec.action_kind == 'request_data'):
                continue
            if (spec.action_kind in {'no_action', 'wait_and_recheck'} or spec.action_code not in playbook['action_codes']
                    or any((spec.rails and rail not in spec.rails) or (spec.channels and channel not in spec.channels)
                           for rail, channel in edges)):
                continue
            action = _action(spec)
            steps = _steps(playbook, spec.action_code)
            if (not steps or not permitted(action, kind, context, _basis(kind), action_deadline)
                    or not _prerequisites(code, action, context, findings, records, obligations)):
                continue
            identifiers_needed = profile['required_ids'] if profile else ()
            checklist = tuple(dict.fromkeys([*playbook['evidence_checklist'], *identifiers_needed]))
            if decision:
                checklist += tuple(decision['checklist'])
            checks = tuple(playbook['preconditions'])
            if review:
                checks += ('recheck_on_is_assumption_not_partner_deadline',)
            identifiers = tuple(sorted({(field, str(value)) for row in records for field in
                                        ('tracking_no', 'expected_remit_date', 'provider_txn_id', 'settlement_id')
                                        if (value := row.get(field)) is not None}))
            sources = tuple(playbook['sources']) + ((profile['source'],) if profile else ())
            choices.append(Option(action, obligations, party, recheck_on=review, deadline=action_deadline,
                                  deadline_risk=action_risk,
                                  evidence_refs=refs, checklist=checklist, preconditions=checks,
                                  steps=steps, contact=profile['channel'] if profile else None,
                                  identifiers=identifiers, sources=sources,
                                  workflow_owner=playbook['responsible_party'],
                                  policy_instruction=decision['instruction'] if decision else None))
    ready = unique_options(eligible_options(context, choices, blocked))
    if ready:
        return ready
    decision = decisions.get(case.primary_code)
    if decision and 'request_evidence' in decision['allowed_actions']:
        verify = Option(_action(get_action('request_evidence')), recheck_on=_day(decision['recheck_on']),
                        deadline=_day(decision['deadline']), deadline_risk=decision['deadline_risk'],
                        checklist=tuple(decision['checklist']), preconditions=tuple(decision['preconditions']),
                        evidence_refs=tuple(sorted(scoped_records)), sources=primary['sources'] if primary else (),
                        steps=(dict(kind='provide', action_code='request_evidence', instruction=decision['instruction']),),
                        workflow_owner=team, policy_instruction=decision['instruction'])
        return eligible_options(context, [verify], blocked) or [no_action_option]
    if undated:
        questions = [Option(_action(get_action('request_evidence')), (), party, recheck_on=tomorrow, deadline_risk=True,
                            checklist=('Hạn khiếu nại và mốc bắt đầu tính hạn', 'Chứng từ cần nộp khi khiếu nại'),
                            preconditions=('verify_claim_deadline', 'review_deadline_unknown'),
                            evidence_refs=tuple(sorted(refs)), sources=primary['sources'] if primary else (),
                            steps=(dict(kind='provide', action_code='request_evidence',
                                        instruction='Hỏi hạn khiếu nại trước khi yêu cầu hoàn khoản khấu trừ.'),),
                            workflow_owner=team) for party, refs in sorted(undated.items())]
        return eligible_options(context, questions, blocked) or [no_action_option]
    if sent:
        return [Option(_action(get_action('wait_and_recheck')), sent, recheck_on=tomorrow,
                       checklist=('Mã yêu cầu hoàn đã bàn giao', 'Kết quả hoàn từ bên thanh toán'),
                       preconditions=('refund_pending',), workflow_owner='accountant')]
    if case.primary_code.startswith('ENG_') or case.money_state == 'unknown' or applied or (
            case.amount_at_stake_vnd and not choices):
        path = applied.get(case.primary_code, {})
        checklist = {
            'FALSE_PAYMENT_SUCCESS': ('Đơn gốc và trạng thái thu tiền', 'Phiếu thu hoặc báo có cùng mã giao dịch'),
            'FEE_OVERCHARGE': ('Xác nhận loại thẻ từ cổng', 'Biểu phí có hiệu lực và phí trên bảng kê'),
            'ORDER_MAPPING_ERROR': ('Chứng từ thu gốc', 'Mã thanh toán và hai đơn liên quan'),
            'ENG_CASH_DRAWER_EXCESS': ('Biên bản kiểm quỹ', 'Phiếu thu và nhật ký ca bán hàng'),
            'ENG_AMBIGUOUS_MATCH': ('Nội dung chuyển khoản trên sao kê gốc', 'Biên nhận chuyển tiền của khách từng đơn'),
            'ENG_PAYOUT_REVERSAL': ('Báo có gốc', 'Báo nợ đảo giao dịch', 'Xác nhận từ bên thanh toán'),
        }.get(case.primary_code, ('Bảng kê chi tiết', 'Tổng quyết toán', 'Sao kê tài khoản nhận tiền')
              if case.case_key.startswith('BATCH-') else ('Chứng từ gốc', 'Xác nhận trạng thái thanh toán'))
        checks = ('requires_verified_engine_evidence',)
        if path.get('agreement_status') == 'conflict':
            checks += ('verify_conflicting_terms',)
            checklist = ('Phụ lục có hiệu lực ưu tiên', 'Xác nhận từ người phụ trách hợp đồng')
        elif applied:
            checklist = ('Điều khoản và hạn phản hồi còn hiệu lực', *checklist)
        cutoff = date.fromisoformat(path['deadline']) if path.get('deadline') else None
        if path.get('deadline_state') == 'past':
            checks += ('check_late_exception',)
            checklist += ('Xác nhận ngoại lệ tiếp nhận sau hạn',)
        verify = Option(Action('request_evidence', 'request_data', 'evidence_review', 'none', False),
                        deadline=cutoff, recheck_on=tomorrow, checklist=checklist, workflow_owner=team,
                        evidence_refs=tuple(sorted(scoped_records)), sources=primary['sources'] if primary else (),
                        steps=(dict(kind='provide', action_code='request_evidence',
                                    instruction='Chỉ xác minh chứng từ, chưa yêu cầu thanh toán.'),),
                        deadline_risk=deadline_at_risk(cutoff, context.cut.date(), ctx.policy.calendar,
                                                       tracked=bool(path)),
                        preconditions=checks)
        return eligible_options(context, [verify], blocked) or [no_action_option]
    return [no_action_option]
