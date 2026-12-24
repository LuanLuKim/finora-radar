"""Internal verification suggestions. They grant no right and set no partner deadline."""
from datetime import date


_CHECKS = {
    'PAYOUT_NETTING': ('Bộ phận đối soát của sàn',
                       'Xin điều khoản về mốc tính phạt và hạn khiếu nại. Nếu tính từ lúc bàn giao cho hãng, cần biên bản bàn giao.',
                       ('Bảng kê có dòng phạt gắn với đơn', 'Cam kết giao hàng', 'Biên nhận có giờ giao thực tế')),
    'COD_NOT_REMITTED': ('Bộ phận thu hộ của hãng vận chuyển',
                         'Đối chiếu tiền sau phí theo vận đơn với bảng kê nộp tiền và sao kê. Kiểm tra cả khoản chuyển gộp.',
                         ('Vận đơn và xác nhận thu hộ', 'Bảng kê nộp tiền theo lô', 'Sao kê ngân hàng')),
    'SETTLEMENT_LATE': ('Bộ phận đối soát của đối tác',
                        'Tra soát lô quá hạn. Kiểm tra khoản chuyển gộp, hoàn tiền và tình trạng tạm giữ.',
                        ('Mã giao dịch', 'Bảng kê theo kỳ', 'Mã chuyển khoản ngân hàng')),
    'IN_TRANSIT': ('Kế toán',
                   'Kiểm tra lại sao kê sau ân hạn. Chưa ghi nhận mất tiền hay yêu cầu đối tác trả thêm.',
                   ('Lịch quyết toán', 'Bảng kê kỳ tiếp theo', 'Sao kê ngân hàng')),
    'PROVIDER_HOLD': ('Bộ phận kiểm soát của đối tác',
                      'Xác minh lý do giữ tiền và hồ sơ để giải tỏa. Lịch dự kiến nội bộ chưa chứng minh đối tác vi phạm.',
                      ('Thông báo giữ tiền', 'Chứng từ giao hàng', 'Xác nhận giải tỏa')),
    'CHARGEBACK': ('Ngân hàng thanh toán thẻ',
                   'Xin thông báo tranh chấp ghi rõ lý do và hạn phản hồi ngay. Đối chiếu giao dịch gốc với ghi nợ.',
                   ('Thông báo tranh chấp', 'Sao kê ghi nợ', 'Hóa đơn và biên nhận giao hàng')),
    'FEE_OVERCHARGE': ('Bộ phận đối soát của đối tác',
                       'So từng khoản trừ với biểu phí đúng thời điểm giao dịch. Khoanh riêng phần vượt có chứng từ.',
                       ('Phụ lục phí', 'Mã giao dịch', 'Chi tiết phí đã trừ')),
    'SHIPPING_OMITTED': ('Bộ phận đối soát của đối tác',
                         'Đối chiếu phí giao hàng khách đã trả với dòng bán hàng và khoản chuyển gộp.',
                         ('Đơn có phí giao hàng', 'Biên nhận thanh toán', 'Bảng kê theo đơn')),
    'DUPLICATE_CAPTURE': ('Kế toán và bộ phận thanh toán',
                          'Đối chiếu riêng từng lần thu với giao dịch hoàn, hủy và tranh chấp trước khi đề xuất hoàn khách.',
                          ('Mã từng lần thu', 'Trạng thái hoàn hoặc hủy từng giao dịch', 'Sao kê ghi nợ')),
    'CANCEL_NOT_REFUNDED': ('Kế toán và bộ phận thanh toán',
                            'Kiểm tra yêu cầu hủy, lần thu gốc và mọi lần hoàn đang xử lý hoặc đã xong để tránh hoàn trùng.',
                            ('Xác nhận hủy đơn', 'Mã giao dịch thu', 'Trạng thái hoàn hoặc hủy ở cổng')),
    'CASH_DRAWER_SHORT': ('Quản lý cửa hàng', 'Đối chiếu tiền thực đếm với doanh số tiền mặt của cả ca.',
                          ('Biên bản kiểm quỹ', 'Báo cáo thu tiền theo ca')),
    'ORDER_MAPPING_ERROR': ('Kế toán', 'Đối chiếu tham chiếu phía cổng với từng đơn trước khi sửa liên kết.',
                            ('Mã đơn trên cổng', 'Đơn bán hàng', 'Sổ phải thu')),
    'TRANSFER_UNMATCHED': ('Kế toán', 'Xác minh đơn ứng với báo có trước khi cấn trừ. Tránh yêu cầu khách trả lại.',
                           ('Báo có có mã tham chiếu', 'Danh sách đơn chờ đối ứng')),
    'PARTIAL_PAYMENT': ('Kế toán', 'Đối chiếu khoản đã thu và mọi điều chỉnh giá trước khi xác nhận phần còn thiếu.',
                        ('Biên nhận thanh toán', 'Hóa đơn và điều chỉnh được duyệt')),
    'FALSE_PAYMENT_SUCCESS': ('Kế toán và bộ phận thanh toán',
                              'Kiểm tra nhật ký máy bán hàng, cổng và sao kê trước khi yêu cầu khách thanh toán.',
                              ('Nhật ký máy bán hàng', 'Kết quả từ cổng', 'Sao kê ngân hàng')),
}
_BOOKS = ('Kế toán', 'So từng dòng bảng kê và chứng từ gốc với sổ. Xác minh sai lệch trước khi đề nghị điều chỉnh.',
          ('Bảng kê chi tiết', 'Chứng từ giao dịch', 'Sổ phải thu'))
_UNKNOWN = ('Kế toán', 'Bổ sung chứng từ gốc và xác minh liên kết trước khi chọn hướng xử lý.', ('Chứng từ gốc',))
_RIGHTS = {
    'PAYOUT_NETTING': ('Căn cứ tính phạt',
                       'Dòng phạt và giờ giao khách chưa chứng minh sàn tính phạt đúng hay sai.',
                       'Phụ lục nêu sự kiện tính phạt, mức phạt và ngoại lệ'),
    'COD_NOT_REMITTED': ('Quyền yêu cầu đối soát COD',
                         'Lịch nộp tiền cho phép kiểm tra khoản chậm. Chưa xác minh thủ tục khiếu nại với hãng.',
                         'Điều khoản tra soát tiền thu hộ'),
    'PROVIDER_HOLD': ('Quyền tạm giữ', 'Chưa đủ căn cứ kết luận đối tác được phép giữ tiền bao lâu.',
                      'Điều khoản giữ tiền, thời hạn và điều kiện giải tỏa'),
    'CHARGEBACK': ('Quyền phản hồi tranh chấp', 'Ghi nợ chưa chứng minh tranh chấp hợp lệ hoặc đã hết hạn phản hồi.',
                   'Thông báo tranh chấp và điều kiện phản hồi của ngân hàng'),
}
_PARTNER = {*_RIGHTS, 'SHIPPING_OMITTED', 'FEE_OVERCHARGE', 'SETTLEMENT_LATE'}


def penalty_hypotheses(path: dict) -> list[dict]:
    """Supply falsifiable tests. A contractual milestone is never proof of the event."""
    basis = path.get('penalty_basis') if path['agreement_ids'] and path['agreement_status'] == 'resolved' else None
    tests = []
    for event, alternative, actual, promised in (
        ('delivery', 'handover', 'Chứng từ ghi giờ giao cho khách', 'Giờ giao khách đã cam kết'),
        ('handover', 'delivery', 'Biên bản bàn giao có giờ hãng nhận hàng', 'Giờ hẹn bàn giao cho hãng'),
    ):
        if 'conflict' in (path['agreement_status'], path['right_status']):
            applicability = 'conflict'
        elif basis not in ('delivery', 'handover'):
            applicability = 'unresolved'
        else:
            applicability = 'applicable' if basis == event else 'not_applicable'
        tests.append(dict(code=path['code'], hypothesis=f'late_{event}', alternative=f'late_{alternative}',
                          applicability=applicability, required_evidence=[actual, promised],
                          supports_when='actual_after_promise', contradicts_when='actual_at_or_before_promise'))
    return tests


def penalty_decision(path: dict, today: date, calendar, *, verified_lines: bool, notice_dates=()) -> dict:
    """Decide the permitted next step, never the validity or amount of a refund."""
    reasons, evidence, requests = [], [], []

    def require(reason, document, request):
        reasons.append(reason)
        evidence.append(document)
        requests.append(request)

    deadline = date.fromisoformat(path['deadline']) if path['deadline_status'] == 'resolved' and path['deadline'] else None
    conflict = ('conflict' in (path['agreement_status'], path['right_status'], path['deadline_status'])
                or any(day != deadline for day in notice_dates)
                or (deadline and path['deadline_state'] != ('past' if deadline < today else 'open')))
    if conflict:
        require('verify_conflicting_terms', 'Xác nhận bản điều khoản có hiệu lực ưu tiên',
                'Các căn cứ chưa thống nhất. Vui lòng xác nhận điều khoản ưu tiên cho giao dịch này.')
        deadline = None
    else:
        if deadline and deadline < today:
            require('check_late_exception', 'Xác nhận ngoại lệ tiếp nhận sau hạn',
                    'Hạn phản hồi đã qua. Vui lòng xác nhận có ngoại lệ tiếp nhận hồ sơ hay không.')
        if path.get('penalty_basis') == 'handover':
            require('verify_handover', 'Biên bản bàn giao cho hãng và giờ hẹn tương ứng',
                    'Phụ lục tính từ giờ bàn giao cho hãng. Vui lòng cung cấp biên bản bàn giao và giờ hẹn tương ứng.')
        elif (not path['agreement_ids'] or path['agreement_status'] != 'resolved'
              or path.get('penalty_basis') != 'delivery' or path['right_status'] != 'resolved'):
            require('verify_penalty_basis', 'Điều khoản quy định mốc tính phạt, mức phạt và ngoại lệ',
                    'Vui lòng cung cấp điều khoản về mốc tính phạt, mức phạt và ngoại lệ. '
                    'Sàn căn cứ vào giờ bàn giao cho hãng hay giờ giao cho khách?')
        if path.get('deadline_start_missing'):
            require('verify_deadline_start', path['deadline_missing'],
                    'Cần chứng từ xác nhận sự kiện bắt đầu tính hạn khiếu nại.')
        elif not deadline:
            require('verify_penalty_deadline', 'Cần xác nhận hạn với sàn ngay, gồm mốc bắt đầu và cách đếm ngày',
                    'Vui lòng xác nhận hạn khiếu nại, mốc bắt đầu và cách đếm ngày.')
        if not verified_lines or path['missing']:
            require('verify_penalty_records', 'Dòng phạt gắn đúng đơn, hợp đồng và chứng từ giao hàng',
                    'Đối chiếu dòng phạt với đúng đơn, hợp đồng và chứng từ giao hàng.')

    # A ready dispute is still a conditional draft for human review. C02 owns the amount.
    if not reasons:
        return dict(allowed_actions=['dispute_penalty'], excluded_actions=[], preconditions=[],
                    checklist=['Đối chiếu mức phạt, ngoại lệ và hồ sơ khiếu nại đã mở'],
                    deadline=deadline.isoformat(), deadline_risk=deadline <= calendar.add_business_days(today, 2),
                    instruction='Đối chiếu giờ giao khách với cam kết, kiểm tra mức phạt và ngoại lệ. '
                                'Chỉ đề nghị điều chỉnh nếu xác nhận khoản khấu trừ sai.')
    checks = ['verify_penalty', *reasons]
    if not deadline:
        checks.append('review_deadline_unknown')
    return dict(allowed_actions=['request_evidence'],
                excluded_actions=[dict(action_code='dispute_penalty', reasons=reasons)],
                preconditions=checks, checklist=evidence, instruction=' '.join(requests),
                deadline=deadline.isoformat() if deadline else None, deadline_risk=True,
                # The request goes out today, so the first useful look is the next working day.
                recheck_on=calendar.add_business_days(today, 1).isoformat())


def resolution_path(code: str, today: date, recheck: date | None, sources: list[dict], claims: list[dict]) -> dict:
    contact, step, documents = _CHECKS.get(code, _BOOKS) if sources else _UNKNOWN
    missing = list(dict.fromkeys(item for c in claims if c['topic'] in {'fee', 'settlement', 'deduction'}
                                 for item in c['missing']))
    if missing:
        step = 'Cần xác minh trước khi xử lý. ' + ' · '.join(missing) + '.'
    path = dict(code=code, next_step=step, contact=contact, evidence=list(documents), deadline=None,
                agreement_ids=[], agreement_status='insufficient', agreement_lookup='not_found', right_status='insufficient',
                deadline_status='not_applicable', deadline_state='not_applicable', missing=missing, sources=sources,
                reminder_on=(recheck if code == 'IN_TRANSIT' and recheck and not missing else today).isoformat())
    if code in _PARTNER:
        title, answer, gap = _RIGHTS.get(code, ('Quyền khiếu nại', 'Chưa có điều khoản xác nhận quyền khiếu nại.',
                                              'Điều kiện tra soát của đối tác'))
        deadline_gap = 'Thông báo hoặc điều khoản ghi rõ mốc bắt đầu, cách đếm ngày và hạn cuối'
        path.update(right_title=title, right=answer, right_missing=[gap], deadline_status='insufficient',
                    deadline_answer='Chưa xác minh được hạn. Cần kiểm tra ngay với đầu mối phụ trách.',
                    deadline_missing=deadline_gap, deadline_state='unknown')
    return path
