"""Render a simulated package from verified evidence slots."""
from collections.abc import Iterable

from backend.agents.pii import mask_pii
from backend.common.canonical import digest

from .actions import Disposition, Option
from .context import RecoveryContext


def verification_message(checks) -> str | None:
    if 'verify_reported_remittance' in checks:
        return ('Tiền thu hộ chưa khớp với sao kê. Vui lòng cung cấp mã lô, danh sách vận đơn '
                'và biên nhận chuyển tiền để đối chiếu với báo có ngân hàng, tránh thu trùng.')
    if 'verify_human_objection' in checks:
        return 'Kế toán đề nghị kiểm tra lại. Vui lòng cung cấp chứng từ gốc để đối chiếu trước khi xử lý tiếp.'
    if 'verify_conflicting_terms' in checks:
        return 'Các phụ lục chưa thống nhất. Vui lòng xác nhận điều khoản có hiệu lực ưu tiên cho giao dịch này.'
    if 'verify_handover' in checks:  # Older proposals are still locked for editing.
        return 'Vui lòng cung cấp biên bản bàn giao và giờ hẹn tương ứng để kiểm tra khoản phạt.'
    if 'check_late_exception' in checks:
        return 'Hạn phản hồi đã qua. Vui lòng xác nhận có thể tiếp nhận hồ sơ theo ngoại lệ nào.'
    if 'verify_claim_deadline' in checks:
        return ('Chưa rõ hạn khiếu nại của khoản khấu trừ này. Vui lòng xác nhận hạn tiếp nhận, mốc bắt đầu tính hạn '
                'và chứng từ cần nộp.')
    return None


def render(context: RecoveryContext, option: Option, known_pii: Iterable[str]) -> dict[str, str] | None:
    action = option.action
    if action.kind in Disposition:
        return None
    subject = {'claim': 'Đề nghị đối soát khoản tiền chưa về', 'refund': 'Xác minh khoản cần hoàn cho KH-••••',
               'book_correction': 'Đề nghị kiểm tra bút toán cần điều chỉnh',
               'chargeback_response': 'Đề nghị kiểm tra chứng từ tranh chấp',
               'request_data': 'Đề nghị bổ sung chứng từ'}[action.kind]
    basis = {'net': 'sau khấu trừ', 'gross': 'trước khấu trừ', 'none': ''}[action.basis]
    amount = f'Số tiền cần đối chiếu: {option.amount_vnd:,} VND ({basis}).' if basis else ''
    request = verification_message(option.preconditions) or 'Kính đề nghị đối chiếu chứng từ và phản hồi bước tiếp theo.'
    if option.policy_instruction:
        request = option.policy_instruction
        if action.kind == 'request_data':
            subject = 'Đề nghị xác minh căn cứ khoản phạt trên bảng kê'
    if action.code == 'dispute_penalty':
        subject = 'Đề nghị đối chiếu khoản phạt trên bảng kê'
        amount = f'Khoản phạt cần đối chiếu là {option.amount_vnd:,} đ.'.replace(',', '.')
    if action.code == 'claim_payout' and 'excess_verified' in option.preconditions:
        subject = 'Đề nghị tra soát phí thu vượt hợp đồng'
        amount = f'Chênh lệch phí cần đối chiếu là {option.amount_vnd:,} đ.'.replace(',', '.')
        request = 'Vui lòng xác nhận biểu phí tại ngày giao dịch và cách xử lý phần chênh lệch.'
    identifiers = '; '.join(f'{field}: {value}' for field, value in option.identifiers)
    party = 'Bộ phận thanh toán' if action.kind == 'refund' else option.responsible_party
    body = '\n'.join(item for item in [subject, f'Mã hồ sơ: {context.ref.case_key}.', amount, identifiers,
                     f'Bên phụ trách: {party}.' if party else '',
                     f'Chứng từ tham chiếu: {", ".join(option.evidence_refs)}.' if option.evidence_refs else '',
                     f'{request} Đây là bản nháp, chưa được gửi.'] if item)
    return mask_pii(dict(subject=subject, partner=party or 'merchant_finance',
                         channel=option.contact or 'Chưa có kênh liên hệ trong dữ liệu thử nghiệm', body=body),
                    known_values=known_pii)


def scopes(context: RecoveryContext, option: Option) -> tuple[list[str], str]:
    subjects = sorted(item.obligation_id for item in option.obligations) or [context.ref.case_key]
    return subjects, digest([context.ref.merchant_id, option.action.family, option.responsible_party, subjects])
