"""Deterministic reporting without an available model."""
from __future__ import annotations

from backend.contracts.models import InvestigationReport

from .scope import CaseScope


_STEP_NAMES = {
    'order': 'đơn hàng', 'payment': 'thanh toán', 'settlement': 'đối soát đối tác',
    'bank': 'sao kê ngân hàng', 'books': 'sổ kế toán', 'carrier_collection': 'thu hộ COD',
    'carrier_fee': 'phí vận chuyển', 'carrier_remittance': 'chuyển tiền thu hộ COD',
    'platform_settlement': 'đối soát sàn', 'refund': 'hoàn tiền',
}


def _money(value: int | None) -> str:
    return f'{value:,} đ'.replace(',', '.') if value is not None else 'chưa có số liệu'


_SOURCE_NAMES = {'payments': 'sổ giao dịch', 'bank_statement': 'sao kê ngân hàng'}
_DUTY_NAMES = {'refund_customer': 'hoàn khách', 'collect_from_customer': 'thu thêm của khách', 'collect_from_partner': 'đòi đối tác',
               'verify_settlement': 'kiểm tra lại với đối tác'}


def _supposed(result: dict | None) -> str:
    """What the trial run would leave to do. Never worded as a conclusion."""
    if result is None or result['money_state'] == 'unknown':
        return ''
    duties = [f"{_DUTY_NAMES[row['kind']]} {_money(row['amount_vnd'])}" for row in result['duties'] if row['kind'] in _DUTY_NAMES and row['amount_vnd']]
    if duties:
        return f" Thử thêm dòng này rồi đối soát lại thì còn: {', '.join(duties)}."
    outcome = {'in_transit': 'tiền đang chờ về', 'received': 'đơn đã đủ tiền', 'batch_review': 'lô trả tiền vẫn còn chênh lệch, phải kiểm tra lô'}
    return f" Thử thêm dòng này rồi đối soát lại thì {outcome[result['money_state']]}." if result['money_state'] in outcome else ''


def _review(fact: dict) -> dict:
    """Name the proposition limited by a source, separately from M1's cause code."""
    kind = fact['kind']
    if kind == 'refund':
        against = 'Có thể lập yêu cầu hoàn cho toàn bộ khoản gốc.'
        text = f"Khoản cần hoàn ban đầu là {_money(fact['original_vnd'])}. "
        if fact['settled_vnd']:
            text += (f"Biên nhận xác nhận đã trả khách {_money(fact['settled_vnd'])}, "
                     f"còn phải hoàn {_money(fact['remaining_vnd'])}.")
        else:
            text += 'Chưa ghi nhận lần hoàn nào thành công.'
        if fact['pending_vnd']:
            text += f" Yêu cầu {_money(fact['pending_vnd'])} đang chờ kết quả. Chưa lập yêu cầu mới."
        else:
            text += f" Yêu cầu mới cần phê duyệt và không được vượt {_money(fact['max_new_request_vnd'])}."
        if not fact['pending_vnd'] and not fact['settled_vnd']:
            against = 'Dùng số thực nhận sau phí làm số hoàn cho khách.'
    elif kind == 'unverified_refund':
        against = 'Đã xác định được số còn phải hoàn.'
        text = 'Chưa đủ căn cứ xác định số còn phải hoàn. Cần đối chiếu từng biên nhận với giao dịch thu gốc.'
    elif kind == 'missing_rows':
        against = 'Các sổ đã đủ dòng để kết luận về đơn này.'
        text = ' '.join(f"{', '.join(ref.split(':', 1)[1] for ref in row['witnesses'])} nhắc tới mã {row['value']} ({_money(row['amount_vnd'])}), "
                        f"nhưng {_SOURCE_NAMES[row['source']]} không có dòng này." for row in fact['rows'])
        text += ' Chưa kết luận thiếu tiền hay thu thừa. Cần bổ sung dòng thiếu.' + _supposed(fact['supposed'])
    elif kind == 'surplus':
        against = 'Khoản dư là doanh thu hoặc tiền tip.'
        text = (f"Khách chuyển dư {_money(fact['amount_vnd'])} so với đơn {fact['order']} ({_money(fact['due_vnd'])}). " + {
            'other_order': f"Phần dư bằng đúng đơn {fact['other']} đang chờ của cùng người gửi. Xác nhận với khách rồi mới ghép.",
            'slipped_zero': 'Số chuyển gấp đúng 10 lần tiền đơn, có thể khách gõ thừa số 0. Hỏi khách trước khi hoàn.',
            'unknown': 'Chưa có chứng từ nói phần dư để làm gì. Hỏi khách: trả đơn khác, tiền tip hay chuyển nhầm.'}[fact['sign']])
    elif kind == 'mapping':
        against = 'Mã đơn trên hệ thống bán hàng khớp với mã đơn của cổng thanh toán.'
        text = ('Cùng một khoản thu được gắn với hai mã đơn khác nhau. '
                'Kiểm tra phân bổ trên sổ, tránh tính thành hai khoản thu.')
    elif kind == 'reported_remittance':
        against = 'Hãng chưa chuyển tiền thu hộ.'
        text = ('Vận đơn có dấu hiệu hãng đã chuyển tiền, nhưng chưa khớp với tiền về ngân hàng.'
                if fact['reported'] else 'Có chứng từ có thể liên quan, chưa xác nhận tiền về cho đơn này.')
        text += (f" Tìm thấy {fact['batch_count']} lô và {fact['credit_count']} dòng báo có cần kiểm tra. "
                 'Đối chiếu mã lô và sao kê để tránh thu trùng.')
    elif kind == 'human_objection':
        against = 'Có thể tiếp tục xử lý theo kết luận ban đầu.'
        text = ('Kế toán báo hãng đã chuyển tiền. Kiểm tra mã lô, biên nhận và báo có ngân hàng.'
                if fact['signal'] == 'reported_remittance' else
                'Kế toán có ý kiến khác với kết luận ban đầu. Cần đối chiếu lại chứng từ gốc.')
        text += ' Tạm dừng yêu cầu thanh toán. Số liệu đối soát chưa thay đổi.'
    elif kind == 'batch':
        against = ('Tổng chi tiết khớp tổng lô.' if fact['stage'] == 'detail_minus_header'
                   else 'Tổng lô khớp số ngân hàng ghi nhận.')
        text = (f"Tổng chi tiết là {_money(fact['lines_vnd'])}, tổng lô là {_money(fact['header_vnd'])}, "
                + ('chưa thấy tiền trên sao kê. ' if fact['bank_vnd'] is None else
                   f"sao kê ghi nhận {_money(fact['bank_vnd'])}. ") +
                'Cần đối chiếu chứng từ cấp lô trước khi quy chênh lệch cho từng đơn.')
    elif kind == 'failed_but_paid':
        against = 'Giao dịch thất bại nên đối tác không trả tiền.'
        payment, *paid = (ref.split(':', 1)[1] for ref in fact['source_refs'])
        text = (f"Cổng thanh toán ghi giao dịch {payment} thất bại, nhưng bảng kê vẫn trả "
                f"{_money(fact['amount_vnd'])} cho giao dịch này ở dòng {', '.join(paid)}. "
                'Tạm dừng hoàn tiền và khiếu nại phí. Hỏi đối tác chứng từ nào đúng.')
    elif kind == 'penalty':
        against = 'Khoản khấu trừ đủ chứng minh việc phạt là hợp lệ.'
        text = f"Bảng kê có dòng phạt {_money(fact['amount_vnd'])}."
        if fact['actual_vnd'] is not None and fact['expected_vnd'] is not None:
            text += (f" Số quyết toán là {_money(fact['actual_vnd'])}, "
                     f"so với mức dự kiến {_money(fact['expected_vnd'])}.")
        if fact.get('agreement_status') == 'conflict':
            text += ' Các phụ lục mâu thuẫn. Cần xác nhận điều khoản ưu tiên.'
        elif fact.get('penalty_basis') == 'handover':
            text += ' Mốc tính phạt là giờ bàn giao cho hãng. Kiểm tra biên bản bàn giao và giờ hẹn với hãng.'
        elif fact.get('penalty_basis') == 'delivery':
            text += ' Mốc tính phạt là giờ giao khách. Kiểm tra giờ cam kết, mức phạt và ngoại lệ.'
        else:
            text += ' Cần kiểm tra điều khoản và mốc tính phạt.'
        text += ' ' + fact.get('deadline_answer', 'Chưa xác minh hạn khiếu nại.')
    else:
        raise ValueError('unknown investigation review kind')
    return {**fact, 'against': against, 'effect': text}


def fallback_report(scope: CaseScope, report_id: str, prompt_version: str, cache_key: str,
                    trace: dict, cause_name: str | None, playbook: dict) -> InvestigationReport:
    """Describe engine observations and scoped gaps without deciding a cause."""
    case = scope.case
    trace['review_binding'] = scope.review_binding
    if scope.hypothesis_tests:
        trace['hypothesis_tests'] = scope.hypothesis_tests
    party = scope.responsible_party or playbook.get('responsible_party')
    if case.money_state == 'in_transit':
        summary = 'Tiền đang về trong hạn; không ghi nhận là thất thoát.'
    elif case.money_state == 'books_only':
        summary = 'Đây là chênh lệch sổ sách, không phải tiền chưa nhận.'
    elif case.cause_status == 'verified':
        summary = 'Kết quả đối soát theo chứng từ hiện có được giữ nguyên. AI không có thêm phát hiện.'
    else:
        summary = 'Kết quả đối soát giữ nguyên; cần đối chiếu chứng từ trước khi kết luận thêm.'
    if cause_name and case.money_state != 'in_transit':
        label = 'Kết quả đối soát' if case.cause_status == 'verified' else 'Dấu hiệu sơ bộ'
        summary = f'{label}: {cause_name}. {summary}'
    basis = f'Mã đối soát: {case.primary_code}.'
    if case.first_divergence_step:
        step = _STEP_NAMES.get(case.first_divergence_step, case.first_divergence_step)
        basis += f' Vị trí lệch đầu tiên: {step}; vị trí lệch không tự xác lập nguyên nhân.'
    if case.cause_status != 'verified':
        basis += ' Nguyên nhân chưa được xác minh đầy đủ.'
        checklist = playbook.get('evidence_checklist', [])
        if checklist and case.money_state != 'in_transit':
            basis += f' Mục đối chiếu theo playbook (không mặc định là thiếu): {", ".join(checklist)}.'
    missing = [{'what': what, 'holder': party or 'accountant'} for what in sorted({
        gap for task in scope.tasks for gap in task.gaps
    })]
    # The agent also publishes this trace on disabled, budget and second-review exits.
    reviews = trace['counterevidence'] = [_review(fact) for fact in scope.review_facts()]
    for row in reviews:
        if row['kind'] == 'reported_remittance':
            missing.extend(dict(what=gap, holder='accountant') for gap in row['missing'])
        elif row['kind'] == 'missing_rows':
            missing.extend(dict(what=f"Dòng có mã {gap['value']} trong {_SOURCE_NAMES[gap['source']]}",
                                holder='bank' if gap['source'] == 'bank_statement' else 'payment_provider') for gap in row['rows'])
    questions = trace['question_gaps'] = scope.decision_gaps()
    missing.extend(dict(what=gap['missing'], holder=gap['holder']) for gap in questions)
    if reviews:
        summary = ' '.join(dict.fromkeys(row['effect'] for row in reviews))
        for test in scope.hypothesis_tests:
            if test['result'] == 'insufficient':
                missing.extend(dict(what=item, holder=party or 'accountant') for item in test['missing_evidence'])
                if test['hypothesis'] == 'late_handover':
                    summary += ' Giờ giao khách chưa chứng minh thời điểm bàn giao cho hãng.'
            elif (test['hypothesis'] == 'late_delivery' and test['observed'] == 'on_time'
                  and test['result'] in ('contradicted', 'unresolved')):
                summary += ' Chứng từ cho thấy khách nhận đúng hạn. Riêng mốc này chưa đủ để kết luận về khoản phạt.'
        notes = []
        for row in reviews:
            if row['kind'] == 'mapping':
                notes.append(f"Giao dịch {row['payment'].split(':')[-1]} gắn với đơn "
                             f"{row['oms_order'].split(':')[-1]} ở hệ thống bán hàng "
                             f"và {row['gateway_order'].split(':')[-1]} ở cổng thanh toán.")
            else:
                statuses = {'completed': 'thành công', 'failed': 'thất bại', 'pending': 'đang chờ',
                            'cancelled': 'đã hủy'}
                receipts = row.get('receipts', {})
                ids = [ref.split(':', 1)[-1] + (f" ({statuses[receipts[ref]]})" if receipts.get(ref) in statuses else '')
                       for ref in row['source_refs'][:8]]
                if ids:
                    notes.append('Đối chiếu ' + ', '.join(ids) + '.')
        basis = ' '.join(dict.fromkeys(notes))
    elif case.primary_code == 'COD_NOT_REMITTED':
        summary = (f"Đã quá hạn chuyển COD. Chưa đối chiếu được khoản {_money(case.amount_at_stake_vnd)} "
                   'với tiền về ngân hàng.')
        if len(scope.orders) == 1:
            expected = scope.orders[0].expected
            if expected.expected_payout_date and expected.due_with_grace:
                summary += (f' Hẹn chuyển {expected.expected_payout_date:%d/%m/%Y}, '
                            f'hết ân hạn {expected.due_with_grace:%d/%m/%Y}.')
        basis = ' '.join(f"{gap['what']} {gap['impact']}" for gap in questions) or basis
    elif case.primary_code == 'FALSE_PAYMENT_SUCCESS' and scope.open_matches[0]:
        credits, payments = ([ref.split(':', 1)[1] for ref in refs] for refs in scope.open_matches)
        summary = (f'Có {len(credits)} khoản báo có đúng số tiền nhưng chưa rõ thuộc giao dịch nào. '
                   'Chưa thể kết luận cửa hàng chưa nhận tiền, nên tạm dừng nhắc thu.')
        basis = (f"Khoản chưa phân bổ: {', '.join(credits[:8])}. Giao dịch có thể khớp: {', '.join(payments[:8])}. "
                 'Cần nội dung chuyển khoản hoặc biên lai của người trả để phân định.')
        missing.append(dict(what='Nội dung chuyển khoản hoặc biên lai chỉ rõ giao dịch', holder='bank'))
    elif case.money_state == 'in_transit' and len(scope.orders) == 1 and scope.orders[0].recheck_on:
        summary += f" Kiểm tra lại khoản {_money(case.amount_at_stake_vnd)} vào {scope.orders[0].recheck_on:%d/%m/%Y}."
    return InvestigationReport(
        report_id=report_id, case_key=case.case_key, merchant_id=case.merchant_id,
        release_id=case.release_id, cause_codes=scope.codes, cause_status=case.cause_status,
        ai_assessment='insufficient', explanation={'accountant': f'{summary} {basis}', 'owner': summary},
        claims=[], rejected_claims=[], missing_data=missing, amount_at_stake_vnd=case.amount_at_stake_vnd,
        responsible_party=party, knowledge_used=[], similar_cases=[], questions_for_accountant=[q['what'] for q in questions],
        proposed_hypotheses=[], source='fallback', model=None, prompt_version=prompt_version,
        cache_key=cache_key, trace=trace,
    )
