"""Verify bounded agent choices without granting authority to model text."""
from backend.governance.validation import validate_amounts

from .actions import Option

RATIONALES = {
    'refund_pending': 'Đã có yêu cầu hoàn đang chờ. Đối chiếu trạng thái và mã giao dịch hoàn trước khi lập yêu cầu mới.',
    'customer_first': 'Ưu tiên xem xét hoàn khoản thu thừa cho khách; đối chiếu tiền của cửa hàng riêng.',
    'inside_window': 'Khoản tiền vẫn trong hạn đối soát. Chờ đến ngày kiểm tra lại thay vì khiếu nại ngay.',
    'observed_arrival': 'Hồ sơ tương tự có chứng từ tiền tự về cho phép kiểm tra lại một lần; đây không phải hạn thanh toán mới.',
    'evidence_ready': 'Chuẩn bị xử lý theo nghĩa vụ đã xác minh và chứng từ hiện có của hồ sơ.',
    'deadline_risk': 'Ưu tiên kiểm tra hạn phản hồi và tập hợp chứng từ hiện có.',
    'missing_evidence': 'Bổ sung chứng từ còn thiếu trước khi đề xuất xử lý tiền hoặc sửa sổ.',
    'no_action': 'Chứng từ hiện tại chưa cho thấy cần thực hiện thêm hành động.',
}


def unique_options(options: list[Option]) -> list[Option]:
    return list({option.selection_id(): option for option in options}.values())


def reasons_for(option: Option) -> list[str]:
    kind = option.action.kind
    if kind == 'refund':
        return ['customer_first']
    if kind == 'wait_and_recheck':
        if 'refund_pending' in option.preconditions:
            return ['refund_pending']
        return ['observed_arrival'] if 'historical_recheck' in option.preconditions else ['inside_window']
    if kind == 'no_action':
        return ['no_action']
    if kind == 'request_data':
        return ['missing_evidence', 'deadline_risk'] if option.deadline_risk else ['missing_evidence']
    return ['deadline_risk', 'evidence_ready'] if option.deadline_risk else ['evidence_ready']


def verify(candidate: dict, options: list[Option], knowledge_ids: set[str], release_id: str = '') -> Option | None:
    selected_id = candidate.get('option_id')
    matches = [item for item in options if item.action.code == candidate.get('action_code') and
               (selected_id is None or item.selection_id(release_id) == selected_id)]
    option = matches[0] if len(matches) == 1 else None
    if (option is None or candidate['amount_basis'] != option.action.basis
            or not validate_amounts({'recoverable_vnd': candidate['recoverable_vnd']},
                                    {'recoverable_vnd': option.amount_vnd})
            or ('rationale' in candidate and candidate['rationale'] not in reasons_for(option))
            or not set(candidate['knowledge_cited']) <= knowledge_ids):
        return None
    return option
