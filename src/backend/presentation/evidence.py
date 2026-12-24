"""Vietnamese, merchant-scoped record details for the accountant's evidence pane."""
from datetime import date, datetime

from backend.agents.pii import mask_pii

from .journey import CHANNEL_VI, FULFILLMENT_VI, OrderBook
from .plain import METHOD_VI
from .view_model import PROVIDER, vnd

# The event dates match the source profile. The subledger has no declared
# transaction date, so expose its recorded update dates explicitly.
_SOURCES = (
    ('sales_orders', 'Đơn bán hàng', 'order_time', 'forecast'),
    ('payments', 'Giao dịch thanh toán', 'initiated_at', 'capture_absence'),
    ('settlements', 'Lô quyết toán', 'settlement_date', 'payout_absence'),
    ('bank_statement', 'Sao kê ngân hàng', 'booking_date', 'bank_absence'),
    ('ar_subledger', 'Sổ chi tiết phải thu', 'updated_at', 'books'),
    ('refunds', 'Yêu cầu hoàn tiền', 'requested_at', 'refund_absence'),
    ('cod_shipments', 'Vận đơn thu hộ', 'picked_at', 'cod_remittance'),
    ('cash_drawer_daily', 'Kiểm quỹ cuối ngày', 'business_date', 'cash_drawer'),
)


def source_summary(ctx, release) -> list[dict]:
    """Summarize observed business dates and source coverage, never connector freshness."""
    if (ctx.merchant_id != release.merchant_id or
            ctx.snapshot.snapshot_digest != release.input_versions.get('snapshot_digest')):
        raise ValueError('source summary context does not match release')
    result = []
    for key, label, field, capability in _SOURCES:
        rows = [r for r in ctx.snapshot.records(key) if r.merchant_id == release.merchant_id]
        dates = [value.isoformat()[:10] for r in rows if (value := r.get(field)) is not None]
        status = release.coverage.get(key, {}).get('status', 'unknown')
        check = release.capabilities.get(capability, {})
        # A composite check can fail because a different source is missing.
        blocked = [reason for reason in check.get('reasons', ()) if reason.startswith(key + ':')]
        available = status == 'complete' and (check.get('available') is True or
                                               bool(check.get('reasons')) and not blocked)
        result.append(dict(key=key, label=label, count=len(rows), earliest=min(dates, default=None),
                           latest=max(dates, default=None), available=available, status=status))
    return result


# Positive field list only. In particular, exclude names, accounts, addresses,
# source descriptions, free-text reasons and the bank balance after a transfer.
_FIELDS = {
    'sales_orders': ('Đơn bán hàng', (
        ('channel_code', 'Kênh bán'), ('channel_order_ref', 'Mã đơn trên kênh'), ('order_time', 'Đặt hàng'),
        ('customer_payable_vnd', 'Khách phải trả'), ('oms_paid_amount_vnd', 'Cửa hàng ghi đã thu'),
        ('fulfillment_status', 'Giao hàng'), ('promise_deliver_by', 'Hẹn giao'),
        ('delivered_at', 'Đã giao'), ('cancelled_at', 'Đã hủy'))),
    'payments': ('Giao dịch thanh toán', (
        ('provider_code', 'Đơn vị thanh toán'), ('method_code', 'Phương thức'),
        ('provider_txn_id', 'Mã giao dịch'), ('provider_order_ref', 'Mã đơn phía đối tác'),
        ('status', 'Trạng thái'), ('initiated_at', 'Khởi tạo'), ('completed_at', 'Thời điểm ghi nhận'),
        ('amount_vnd', 'Số tiền giao dịch'), ('fee_vnd', 'Phí và khấu trừ trên giao dịch'),
        ('net_vnd', 'Sau phí trên giao dịch'))),
    'refunds': ('Hoàn tiền', (
        ('payment_id', 'Giao dịch gốc'), ('provider_refund_id', 'Mã hoàn phía đối tác'),
        ('status', 'Trạng thái'), ('requested_at', 'Yêu cầu hoàn'), ('completed_at', 'Hoàn tất'),
        ('amount_vnd', 'Số tiền hoàn'))),
    'cod_shipments': ('Vận đơn thu hộ', (
        ('carrier', 'Đơn vị giao hàng'), ('tracking_no', 'Mã vận đơn'), ('order_id', 'Mã đơn'),
        ('picked_at', 'Nhận hàng'), ('delivered_at', 'Giao hàng'), ('cod_amount_vnd', 'Tiền thu hộ'),
        ('carrier_fee_vnd', 'Phí hãng theo hợp đồng'), ('expected_remit_date', 'Ngày hẹn chuyển'),
        ('remittance_status', 'Trạng thái chuyển tiền'), ('remitted_at', 'Thực chuyển'))),
    'settlement_lines': ('Dòng bảng kê', (
        ('provider_code', 'Đối tác'), ('channel_order_ref', 'Mã đơn trên kênh'),
        ('provider_txn_id', 'Mã giao dịch'), ('line_type', 'Loại dòng'), ('amount_vnd', 'Số tiền trên dòng'))),
    'settlements': ('Lô chi trả', (
        ('provider_code', 'Đối tác'), ('settlement_date', 'Ngày quyết toán'), ('paid_out_at', 'Thực chi'),
        ('gross_credit_vnd', 'Tổng cộng'), ('gross_debit_vnd', 'Tổng trừ'), ('net_vnd', 'Thực chi cả lô'))),
    'bank_statement': ('Sao kê ngân hàng', (
        ('bank_name', 'Ngân hàng'), ('bank_ref', 'Mã giao dịch ngân hàng'),
        ('booking_date', 'Ngày hạch toán'), ('value_date', 'Ngày giá trị'), ('amount_vnd', 'Số tiền trên sao kê'))),
    'ar_subledger': ('Sổ chi tiết phải thu', (
        ('order_id', 'Mã đơn'), ('updated_at', 'Cập nhật sổ'), ('invoice_ar_vnd', 'Phải thu phát sinh'),
        ('cash_booked_vnd', 'Tiền mặt đã ghi'), ('bank_booked_vnd', 'Tiền gửi đã ghi'),
        ('fee_booked_vnd', 'Phí đã ghi'), ('commission_booked_vnd', 'Hoa hồng đã ghi'),
        ('withholding_booked_vnd', 'Khấu trừ đã ghi'), ('shipping_expense_booked_vnd', 'Phí giao hàng đã ghi'),
        ('revenue_511_vnd', 'Doanh thu đã ghi'), ('liability_3387_vnd', 'Dư Có 3387'),
        ('open_ar_vnd', 'Phải thu còn lại'))),
    'gl_journal': ('Bút toán sổ cái', (
        ('journal_id', 'Số bút toán'), ('order_id', 'Mã đơn'), ('posted_at', 'Ngày ghi sổ'),
        ('account_code', 'Tài khoản'), ('debit_vnd', 'Ghi Nợ'), ('credit_vnd', 'Ghi Có'))),
    'cash_drawer_daily': ('Biên bản kiểm quỹ', (
        ('business_date', 'Ngày bán'), ('expected_cash_vnd', 'Tiền mặt theo máy bán hàng'),
        ('counted_cash_vnd', 'Thực đếm'), ('variance_vnd', 'Chênh lệch cả ngày'))),
}
_STATUS = {'success': 'Thành công', 'failed': 'Thất bại', 'held': 'Đang tạm giữ', 'partial': 'Thanh toán một phần',
           'pending': 'Đang chờ', 'collected_by_carrier': 'Hãng đã thu hộ', 'completed': 'Đã hoàn tất',
           'remitted': 'Đã chuyển', 'paid': 'Đã trả'}
_LINE = {'sale': 'Tiền bán hàng', 'platform_subsidy': 'Trợ giá sàn', 'commission': 'Hoa hồng',
         'payment_fee': 'Phí thanh toán', 'withholding': 'Khấu trừ', 'shipping_fee': 'Phí giao hàng',
         'refund': 'Hoàn tiền', 'penalty': 'Phạt', 'adjustment': 'Điều chỉnh'}
_NAMES = {'channel_code': CHANNEL_VI, 'fulfillment_status': FULFILLMENT_VI, 'provider_code': PROVIDER,
          'carrier': PROVIDER, 'method_code': METHOD_VI, 'line_type': _LINE, 'status': _STATUS,
          'remittance_status': _STATUS}


def _format(field, value):
    if isinstance(value, datetime):
        return value.strftime('%d/%m/%Y %H:%M:%S')
    if isinstance(value, date):
        return value.strftime('%d/%m/%Y')
    if field.endswith('_vnd'):
        return vnd(value)
    if field in _NAMES:
        return _NAMES[field].get(value, 'Chưa xác định')
    return str(value)


def _payouts(book, record):
    """Use confirmed links only. Never infer batch membership from amount or date."""
    if record.collection == 'settlements':
        return [record.key]
    if record.collection == 'settlement_lines':
        return [record.get('settlement_id')]
    if record.collection == 'bank_statement':
        return sorted({item.target.key for item in book.release.allocations
                       if item.layer == 'bank->settlement' and item.source.key == record.key and item.target})
    if record.collection == 'payments':
        lines = [book.records.get(str(link.source)) for link in book.release.links
                 if link.relation == 'line->payment' and link.status == 'confirmed' and link.target.key == record.key]
        return sorted({line.get('settlement_id') for line in lines if line and line.get('settlement_id')})
    return []


def evidence_for(book: OrderBook, ref: str) -> dict[str, str]:
    """Resolve a case's source ref within this order book, keeping raw source text private."""
    record = book.records.get(ref)
    if not record or record.merchant_id != book.release.merchant_id or record.collection not in _FIELDS:
        return {'label': 'Chứng từ', 'detail': 'Chưa có chứng từ chi tiết trong dữ liệu của cửa hàng.'}
    label, fields = _FIELDS[record.collection]
    lines = [f'{label} {record.key.split("|")[-1]}']
    for field, title in fields:
        value = record.get(field)
        if value is not None and value != '':
            lines.append(f'{title} · {_format(field, value)}')
    if record.collection == 'payments':
        for link in book.release.links:
            if link.relation == 'bank->payment' and link.status == 'confirmed' and link.target.key == record.key:
                bank = book.records.get(str(link.source))
                if bank and bank.merchant_id == book.release.merchant_id:
                    lines.append(f'Dòng sao kê · {bank.key}')
    for batch_id in _payouts(book, record):
        batch = book.settlements.get(batch_id)
        if not batch or batch.merchant_id != book.release.merchant_id:
            continue
        if record.collection != 'settlements':
            lines.append(f'Mã lô chi trả · {batch_id}')
        if record.collection == 'bank_statement':
            lines.append('Đối chiếu với tổng cả lô. Một lô có thể nhận nhiều lần ghi Có.')
            continue
        if record.collection != 'settlements' and batch.get('paid_out_at'):
            lines.append(f"Thời điểm chi trả · {_format('paid_out_at', batch.get('paid_out_at'))}")
        for item in book.release.allocations:
            if item.layer != 'bank->settlement' or not item.target or item.target.key != batch_id:
                continue
            bank = book.records.get(str(item.source))
            if bank and bank.merchant_id == book.release.merchant_id:
                lines.append(f'Dòng sao kê cả lô · {bank.key}')
    return {'label': label, 'detail': mask_pii('\n'.join(lines))}
