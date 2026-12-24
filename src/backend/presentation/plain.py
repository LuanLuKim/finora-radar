"""Đổi mã máy và câu mẫu tiếng Anh thành lời người dùng đọc được. Chỉ dùng khi hiển thị; dữ liệu gốc giữ nguyên."""
import re

from backend.common.labels import METHOD_VI, PARTNER_VI

CAUSE_TITLES = {
    'IN_TRANSIT': 'Tiền đang trên đường về',
    'COD_NOT_REMITTED': 'Đơn vị giao hàng chưa chuyển tiền thu hộ',
    'SETTLEMENT_LATE': 'Đối tác trả tiền trễ hạn',
    'SHIPPING_OMITTED': 'Đối tác trả thiếu phí giao hàng',
    'PAYOUT_NETTING': 'Cần đối chiếu căn cứ tính phạt của sàn',
    'TRANSFER_UNMATCHED': 'Tiền chuyển khoản chưa gắn vào đơn',
    'FALSE_PAYMENT_SUCCESS': 'Máy báo đã thu nhưng không có tiền',
    'WITHHOLDING_NOT_ACCRUED': 'Chưa ghi sổ khoản sàn khấu trừ',
}
FIELD_VI = {
    'tracking_no': 'mã vận đơn', 'proof_of_delivery': 'bằng chứng đã giao hàng',
    'collection_status': 'trạng thái thu hộ', 'expected_remit_date': 'ngày hẹn chuyển tiền thu hộ',
    'expected_payout_date': 'ngày hẹn trả tiền', 'settlement_id': 'mã đợt trả tiền của đối tác',
    'provider_txn_id': 'mã giao dịch của đối tác', 'provider_order_ref': 'mã đơn phía đối tác',
    'channel_order_ref': 'mã đơn trên sàn', 'order_id': 'mã đơn hàng', 'bank_reference': 'mã chuyển khoản ngân hàng',
    'hold_reason': 'lý do tạm giữ', 'order_record': 'thông tin đơn hàng', 'acquirer_notice': 'thông báo tranh chấp thẻ',
    'reason_code': 'mã lý do tranh chấp', 'invoice': 'hóa đơn', 'penalty_line': 'dòng trừ tiền phạt',
    'delivered_at': 'thời điểm giao hàng', 'promised_at': 'thời điểm hẹn giao', 'payment_status': 'trạng thái thanh toán',
    'refund_status': 'trạng thái hoàn tiền', 'effective_contract': 'hợp đồng đang áp dụng', 'actual_fee': 'phí thực bị trừ',
    'fee_difference': 'phần phí chênh lệch', 'settlement_fee': 'phí trên bảng kê', 'ledger_entries': 'bút toán trên sổ',
    'refund_record': 'chứng từ hoàn tiền', 'payout_debit': 'dòng trừ tiền hoàn', 'subsidy_line': 'dòng sàn trợ giá',
    'commission_line': 'dòng hoa hồng sàn', 'withholding_line': 'dòng khấu trừ', 'receipt_amount': 'số tiền nhận được',
    'receipt_timestamp': 'thời điểm nhận tiền', 'candidate_orders': 'các đơn có thể khớp',
    'payment_record': 'chứng từ thanh toán', 'remaining_balance': 'số tiền còn thiếu',
    'order_shipping': 'phí giao hàng của đơn', 'settlement_line': 'dòng bảng kê của đối tác',
    'pos_log': 'nhật ký máy thanh toán', 'provider_status': 'trạng thái bên cổng thanh toán',
    'cash_count': 'biên bản đếm tiền mặt', 'report_of_shortfall': 'biên bản thiếu tiền',
}
# Mã trạng thái hay lọt vào câu AI viết.
PROSE_VI = dict(FIELD_VI, remitted_at='thời điểm chuyển tiền', remittance_status='trạng thái chuyển tiền',
                carrier='đơn vị giao hàng', pending='đang chờ', unsettled='chưa được trả',
                payout='tiền đối tác trả', settlement='bảng kê')
RECORD_VI = {'sales_orders': 'đơn hàng', 'bank_statement': 'sao kê', 'payments': 'giao dịch',
             'settlement_lines': 'dòng bảng kê', 'cod_shipments': 'vận đơn', 'ar_subledger': 'bút toán',
             'gl_journal': 'bút toán sổ cái',
             'refunds': 'khoản hoàn', 'contracts': 'hợp đồng', 'cash_drawer_daily': 'sổ két'}

_RECORD = re.compile(r'\b(' + '|'.join(RECORD_VI) + r'):([\w|.-]*\w)')
_WORD = re.compile(r'\b(' + '|'.join(sorted(PROSE_VI, key=len, reverse=True)) + r')\b')
_CONTRACT = re.compile(r'payout T\+(\d+) business days, cutoff (\d+):00 local; fee (\d+) bps \+ (\d+) VND, '
                       r'commission (\d+) bps, payment fee (\d+) bps, withholding (\d+) bps\.'
                       r'(?: SLA grace: (\d+) business days\.)?')
_PROCESS = re.compile(r'Sandbox partner process: [^;]*; reference fields: (.*?)\. Claim window: ([^;]*); '
                      r'response expectation: (.*)\.')


def partner_name(code):
    return PARTNER_VI.get(code, code)


def cause_name(code, causes):
    return CAUSE_TITLES.get(code) or (causes[code].name_vi if code in causes else 'Vấn đề khác')


def humanize(text, causes=None):
    if not isinstance(text, str):
        return text
    for code in sorted(causes or {}, key=len, reverse=True):
        if '_' in code:
            text = re.sub(rf'\b{code}\b', causes[code].name_vi, text)
    text = _RECORD.sub(lambda m: f'{RECORD_VI[m[1]]} {m[2].split("|")[-1]}', text)
    return _WORD.sub(lambda m: PROSE_VI[m[1]], text)


def _percent(bps):
    return f'{bps / 100:g}'.replace('.', ',') + '%'


def _terms(match):
    days, cutoff, fee, fixed, commission, payment, withholding = map(int, match.groups()[:7])
    parts = [f'Tiền về {"ngay trong ngày" if not days else f"sau {days} ngày làm việc"}'
             + (f', chốt sổ lúc {cutoff}:00.' if cutoff < 24 else '.')]
    charges = []
    if fee or fixed:
        money = f'{fixed:,}'.replace(',', '.') + 'đ'
        charges.append('phí ' + ' + '.join(x for x in (_percent(fee) if fee else '', money if fixed else '') if x)
                       + ' mỗi giao dịch')
    charges += [f'{name} {_percent(value)}' for name, value in
                (('hoa hồng', commission), ('phí thanh toán', payment), ('khấu trừ', withholding)) if value]
    parts.append(('Bị trừ: ' + ', '.join(charges) + '.') if charges else 'Không mất phí.')
    if match[8] and int(match[8]):
        parts.append(f'Trễ quá {match[8]} ngày làm việc so với hẹn thì tính là quá hạn.')
    return ' '.join(parts)


def _history(item, causes):
    size, counts = item.get('sample_size', 0), item.get('outcome_counts') or {}
    arrived, adjusted = counts.get('self_arrived_after_days', 0), counts.get('partner_adjusted', 0)
    proven = arrived + adjusted + counts.get('verified_unattributed', 0)
    until = str((item.get('data_window') or {}).get('through', ''))[:10].split('-')[::-1]
    text = f'Đã gặp {size} lần: {arrived} lần tiền tự về, {adjusted} lần đối tác bù, {size - proven} lần chưa thấy giải quyết'
    text += f' (tính đến {"/".join(until)}).' if len(until) == 3 else '.'
    if item.get('median_arrival_business_days') is not None:
        text += f' Thường trễ khoảng {item["median_arrival_business_days"]:g} ngày làm việc.'
    if not item.get('can_suggest_wait'):
        text += ' Còn quá ít lần để khuyên nên chờ.'
    return text


def knowledge_view(item, causes):
    """Thêm group, statement_vi và about_vi cho một mục tri thức đã ở dạng dict."""
    subject, statement = item.get('subject') or {}, item['statement']
    code, partner, method = subject.get('code'), subject.get('partner'), subject.get('method') or subject.get('channel')
    who = ' · '.join(x for x in (partner_name(partner) if partner else None, METHOD_VI.get(method)) if x)
    about, group = who, 'notes'
    contract, process = _CONTRACT.search(statement), _PROCESS.search(statement)
    if contract and item.get('tier') == 'policy':
        group, text = 'terms', _terms(contract)
    elif process and item.get('tier') == 'policy':
        group = 'process'
        fields = [FIELD_VI.get(x.strip(), x.strip()) for x in process[1].split(',') if x.strip() != 'unknown']
        text = ('Khi hỏi đối tác, gửi kèm: ' + ', '.join(fields) + '.') if fields else 'Chưa rõ cần gửi gì cho đối tác.'
        if process[2] == 'unknown' and process[3] == 'unknown':
            text += ' Chưa rõ hạn khiếu nại và bao lâu đối tác trả lời.'
    elif statement.startswith('Playbook ') and code in causes:
        group, about = 'playbook', cause_name(code, causes)
        text = humanize(causes[code].default_action_vi, causes)
        evidence = re.search(r'Evidence: (.*?)\.(?: |$)', statement)
        if evidence:
            text += ' Cần chuẩn bị: ' + ', '.join(FIELD_VI.get(x.strip(), x.strip()) for x in evidence[1].split(',')) + '.'
    elif item.get('tier') == 'observed':
        group, text = 'history', _history(item, causes)
        about = ' · '.join(x for x in (cause_name(code, causes) if code else None, who) if x)
    else:
        text = humanize(statement, causes)
    return dict(item, group=group, statement_vi=text, about_vi=about or 'Cửa hàng')
