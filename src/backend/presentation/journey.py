"""Thông tin đơn, hành trình tiền và biểu mẫu gửi đối tác, chiếu từ release và snapshot. Không đọc PII người mua."""
from backend.contracts.trace import trace_orders
from backend.financial_intelligence.forecast import charge_terms
from backend.financial_intelligence.matching import CAPTURE_OK, build_index
from backend.financial_intelligence.model import Dim
from backend.investigation.remittance import reported_remittance

from .plain import partner_name
from .view_model import BOOKS_TITLES, PROVIDER, method_label, vnd

CHANNEL_VI = {'POS': 'Tại quầy', 'WEB': 'Website', 'SHOPEE': 'Shopee', 'TIKTOK': 'TikTok Shop',
              'GRAB': 'GrabFood', 'SFOOD': 'ShopeeFood', 'SPF': 'ShopeeFood', 'LAZADA': 'Lazada'}
FULFILLMENT_VI = {'delivered': 'Đã giao', 'cancelled': 'Đã hủy', 'returned': 'Đã trả hàng', 'shipping': 'Đang giao',
                  'in_transit': 'Đang giao', 'pending': 'Chờ giao', 'completed': 'Hoàn tất'}
_LATE = {'COD_NOT_REMITTED', 'SETTLEMENT_LATE', 'PROVIDER_HOLD'}
# Nội dung thư dùng chung cho mọi đơn cùng nguyên nhân; chỉ danh sách đơn phía dưới thay đổi.
_REQUESTS = {
    'COD_NOT_REMITTED': 'Cửa hàng chưa đối chiếu được tiền thu hộ với báo có ngân hàng. Vui lòng cung cấp mã lô, '
                        'danh sách vận đơn và biên nhận chuyển tiền để kiểm tra, tránh thu trùng.',
    'SETTLEMENT_LATE': 'Các giao dịch dưới đây đã thành công nhưng quá hạn quyết toán, cửa hàng chưa nhận được tiền. '
                       'Đề nghị quyết toán và gửi mã đợt trả tiền để đối chiếu.',
    'PROVIDER_HOLD': 'Các giao dịch dưới đây đang bị tạm giữ quá hạn. Đề nghị cho biết lý do giữ, chứng từ cần bổ sung '
                     'và ngày trả tiền.',
    'FEE_OVERCHARGE': 'Các giao dịch dưới đây bị trừ phí cao hơn mức trong hợp đồng. Đề nghị đối chiếu biểu phí và '
                      'hoàn phần chênh.',
    'SHIPPING_OMITTED': 'Bảng kê của các đơn dưới đây chỉ có tiền hàng, thiếu phí giao hàng khách đã trả. Đề nghị '
                        'bổ sung phần còn thiếu vào kỳ quyết toán tiếp theo.',
    'PAYOUT_NETTING': 'Bảng kê ghi nhận khoản phạt cho các đơn dưới đây. Vui lòng cung cấp điều khoản áp dụng, '
                      'cách tính và hạn khiếu nại. Xin xác nhận sàn căn cứ vào giờ bàn giao cho hãng vận chuyển '
                      'hay giờ giao cho khách, kèm chứng từ ghi nhận mốc đó. Hiện chỉ yêu cầu xác minh chứng từ.',
    'FALSE_PAYMENT_SUCCESS': 'Cửa hàng ghi nhận đã thu các đơn dưới đây nhưng không thấy giao dịch thành công và không '
                             'có tiền về. Đề nghị xác nhận trạng thái từng giao dịch.',
    'CHARGEBACK': 'Cửa hàng bị trừ tiền do tranh chấp thẻ ở các đơn dưới đây. Đề nghị gửi mã lý do tranh chấp và hạn '
                  'nộp chứng từ.',
    'DUPLICATE_CAPTURE': 'Kiểm tra từng lần thu và lịch sử hoàn. Khi không còn lệnh chờ, chỉ hoàn khoản thu trùng '
                         'còn thiếu qua phương thức thanh toán ban đầu. Lưu mã hoàn và chứng từ xác nhận.',
    'CANCEL_NOT_REFUNDED': 'Đối chiếu giao dịch gốc, xác nhận hủy và lịch sử hoàn. Khi không còn lệnh chờ, chỉ '
                           'hoàn số còn thiếu qua phương thức ban đầu. Lưu mã hoàn và chứng từ xác nhận.',
    'CASH_DRAWER_SHORT': 'Két tiền mặt thiếu so với doanh số ở ngày dưới đây. Đề nghị kiểm tra ca thu ngân và lập '
                         'biên bản.',
    'PARTIAL_PAYMENT': 'Các đơn dưới đây mới ghi nhận thanh toán một phần. Vui lòng kiểm tra chứng từ và '
                       'thanh toán phần còn thiếu nếu chưa trả đủ.',
}


def _day(value):
    return value.isoformat()[:10] if value else None


def _iso(value):
    return value.isoformat() if value else None


def _payment_status(state, pay, captures):
    if state and state.primary_code == 'FALSE_PAYMENT_SUCCESS':
        return 'Cửa hàng báo đã thu, chưa có giao dịch thành công'
    if state and state.money_state == 'unapplied':
        return 'Đã nhận chuyển khoản, chờ gắn vào đơn'
    if state and state.money_state == 'misallocated':
        return 'Cần kiểm tra đơn được gắn giao dịch'
    if state and state.primary_code == 'DUPLICATE_CAPTURE' and len(captures) > 1:
        return f'Thu trùng · {len(captures)} giao dịch thành công'
    if state and state.refund_balance and state.refund_balance['status'] == 'settled':
        return 'Đã hoàn đủ cho khách'
    if state and state.expected.capture_schedule:
        return f'Thanh toán thành {len(captures)} lần'
    if not pay:
        return 'Chưa có chứng từ thanh toán'
    if pay.get('status') in CAPTURE_OK:
        return {'CASH': 'Đã thu tại quầy', 'COD': 'Đơn vị giao hàng đã thu hộ',
                'ESCROW': 'Sàn đã ghi nhận thanh toán'}.get(pay.get('method_code'), 'Thanh toán thành công')
    return {'partial': 'Đã thanh toán một phần', 'held': 'Đối tác đang tạm giữ',
            'pending': 'Chờ xác nhận thanh toán', 'failed': 'Giao dịch thất bại'}.get(
                pay.get('status'), 'Chưa xác định trạng thái thanh toán')


def form_message(code, party, shop):
    """Biểu mẫu chung theo nguyên nhân và đối tác."""
    if code in BOOKS_TITLES:
        return (f'Đề nghị đối chiếu và điều chỉnh sổ kế toán của {shop}. {BOOKS_TITLES[code][1]} '
                'Kiểm tra chứng từ từng đơn và lưu mã bút toán điều chỉnh.')
    body = _REQUESTS.get(code, 'Đề nghị đối chiếu chứng từ của các đơn dưới đây và phản hồi bước xử lý tiếp theo.')
    greeting = f'Kính gửi {party},' if party else 'Kính gửi quý đối tác,'
    return f'{greeting}\n{body}\nTrân trọng,\n{shop}'


class OrderBook:
    """Dữ liệu đơn của một release; dựng một lần cho mỗi request."""

    def __init__(self, ctx, release):
        snap = ctx.snapshot
        self.ctx, self.release = ctx, release
        self._charge_index = None
        self.orders = {o.key: o for o in snap.records('sales_orders') if o.merchant_id == release.merchant_id}
        self.states = {s.order_id: s for s in release.orders}
        self.traces = trace_orders(ctx, release)
        self.records = {f'{name}:{r.key}': r for name in
                        ('sales_orders', 'payments', 'settlement_lines', 'cod_shipments', 'bank_statement',
                         'refunds', 'ar_subledger', 'cash_drawer_daily', 'settlements')
                        for r in snap.records(name) if r.merchant_id == release.merchant_id}
        self.lines = {}
        for line in snap.records('order_lines'):
            if line.merchant_id in {None, release.merchant_id} and line.get('order_id') in self.orders:
                self.lines.setdefault(line.get('order_id'), []).append(line)
        self.settlements = {r.get('settlement_id') or r.key: r for r in snap.records('settlements')
                            if r.merchant_id == release.merchant_id}
        merchant = next((r for r in snap.records('merchants') if r.merchant_id == release.merchant_id), None)
        self.shop = (merchant.get('trade_name') if merchant else None) or release.merchant_id

    def _linked(self, oid, collection):
        refs = [ref for step in self.traces.get(oid, ()) for ref in step.source_refs
                if ref.startswith(collection + ':')]
        return [self.records[ref] for ref in dict.fromkeys(refs) if ref in self.records]

    def _payments(self, oid):
        return sorted(self._linked(oid, 'payments'), key=lambda row: (
            _iso(row.get('completed_at') or row.get('initiated_at')) or '', row.key))

    def payment_provider(self, oid):
        """Mã đối tác thu tiền, độc lập với người được hoàn và kênh đặt hàng."""
        rows = self._payments(oid)
        collected = [row for row in rows if row.get('status') in CAPTURE_OK or row.get('status') == 'partial']
        providers = {row.get('provider_code') for row in collected or rows if row.get('provider_code')}
        if not providers:
            providers = {row.get('carrier') for row in self._linked(oid, 'cod_shipments') if row.get('carrier')}
        return next(iter(providers)) if len(providers) == 1 else None

    def info(self, oid):
        order, state = self.orders.get(oid), self.states.get(oid)
        if order is None:
            return None
        payments = self._payments(oid)
        captures = [p for p in payments if p.get('status') in CAPTURE_OK]
        terms = {}
        if len(captures) > 1:
            if self._charge_index is None:
                providers = frozenset(term.provider_code for term in self.ctx.policy.contracts)
                self._charge_index = build_index(self.ctx.snapshot, providers, self.ctx.engine_config)
            terms = charge_terms(self._charge_index, self.ctx.policy, order)
        partial = [p for p in payments if p.get('status') == 'partial']
        pay = (captures or partial or payments or [None])[0]
        shipments = self._linked(oid, 'cod_shipments')
        shipment = shipments[0] if len(shipments) == 1 else None
        carrier = shipment.get('carrier') if shipment else None
        method_code = 'COD' if shipment else pay.get('method_code') if pay else None
        method = method_label(pay) if pay else (f'COD · {partner_name(carrier)}' if carrier else 'Chưa rõ phương thức')
        delivered_at = shipment.get('delivered_at') if shipment else order.get('delivered_at')
        received = state.attributed_receipt_vnd if state else None
        if state and state.money_state == 'unknown' and not received and not self._linked(oid, 'bank_statement'):
            received = None
        if method_code == 'CASH':
            amounts = [row.get('amount_vnd') for row in captures + partial if row.get('method_code') == 'CASH']
            # A drawer shortage belongs to the day. C02 links it to an order for
            # investigation, but the POS amount isn't a confirmed receipt for that order.
            received = (sum(amounts) if state and state.money_state == 'received' and amounts
                        and None not in amounts else None)
        bank_dates = [row.get('value_date') or row.get('booking_date') for row in self._linked(oid, 'bank_statement')
                      if (row.get('amount_vnd') or 0) > 0]
        refunds = self._linked(oid, 'refunds')
        expected = state.expected if state else None
        channel = order.get('channel_code')
        return dict(
            order_id=oid, ordered_at=_iso(order.get('order_time')),
            channel=CHANNEL_VI.get(channel, channel), channel_ref=order.get('channel_order_ref'),
            fulfillment=FULFILLMENT_VI.get(order.get('fulfillment_status'), order.get('fulfillment_status')),
            delivered_at=_iso(delivered_at), promise_deliver_by=_iso(order.get('promise_deliver_by')),
            cancelled_at=_iso(order.get('cancelled_at')),
            items=[dict(name=line.get('product_name'), qty=line.get('qty'), amount_vnd=line.get('line_amount_vnd'))
                   for line in sorted(self.lines.get(oid, ()), key=lambda x: x.key)],
            payable_vnd=order.get('customer_payable_vnd'),
            method=method, method_code=method_code, payment_status=_payment_status(state, pay, captures),
            txn_ref=pay.get('provider_txn_id') if len(payments) == 1 else None,
            payments=[dict(id=p.key, txn_ref=p.get('provider_txn_id'), **terms.get(p.key, {}),
                           at=_iso(p.get('completed_at') or p.get('initiated_at')), status=p.get('status'),
                           amount_vnd=p.get('amount_vnd'), fee_vnd=p.get('fee_vnd'), net_vnd=p.get('net_vnd'),
                           provider=PROVIDER.get(p.get('provider_code'), p.get('provider_code'))) for p in payments],
            refunds=[dict(id=r.key, at=_iso(r.get('completed_at') or r.get('requested_at')),
                          status=r.get('status'), amount_vnd=r.get('amount_vnd')) for r in refunds],
            refund_balance=state.refund_balance if state else None,
            partner_ref=(shipment.get('tracking_no') if shipment else None)
            or (pay.get('provider_order_ref') if pay else None) or order.get('channel_order_ref'),
            tracking_no=shipment.get('tracking_no') if shipment else None,
            carrier=partner_name(carrier), remitted_at=_iso(shipment.get('remitted_at')) if shipment else None,
            reported_remittance=any(reported_remittance(r) for r in shipments),
            carrier_fee_vnd=shipment.get('carrier_fee_vnd') if shipment else None,
            expected_net_vnd=expected.contractual_net_vnd if expected else None,
            rail_basis=expected.rail_basis if expected else None,
            net_assumption=' '.join(expected.assumptions) if expected and expected.assumptions else None,
            due_date=_day(expected.expected_payout_date) if expected and method_code != 'CASH' else None,
            investigation_payout_date=_day(expected.investigation_payout_date) if expected else None,
            due_with_grace=_day(expected.due_with_grace) if expected and method_code != 'CASH' else None,
            recheck_on=_day(state.recheck_on) if state else None,
            money_state=state.money_state if state else 'unknown', books_state=state.books_state if state else 'unknown',
            bank_date=_day(max(filter(None, bank_dates), default=None)), received_vnd=received)

    def journey(self, oid, party=None):
        """Các bước tiền đi: ok (đã khớp), bad (kẹt), wait (chưa tới)."""
        info = self.info(oid)
        if not info:
            return []
        provider = self.payment_provider(oid)
        partner = PROVIDER.get(provider, provider)
        carrier = info['carrier'] or (partner if info['method_code'] == 'COD' else None) or 'Đơn vị giao hàng'
        payment = {'CASH': 'Thu tiền tại quầy', 'ESCROW': 'Thanh toán qua sàn',
                   'VIETQR': 'Chuyển khoản QR', 'TRANSFER': 'Khách chuyển khoản'}.get(
                       info['method_code'], 'Khách thanh toán')
        labels = {'order': 'Đặt hàng', 'payment': payment, 'carrier_collection': f'{carrier} giao hàng và thu hộ',
                  'carrier_fee': f'Phí hãng {carrier}', 'carrier_remittance': f'{carrier} chuyển tiền thu hộ',
                  'platform_settlement': f'{partner or "Sàn"} trả tiền',
                  'settlement': f'{partner or "Đối tác"} quyết toán', 'bank': 'Tiền về tài khoản',
                  'cash_drawer': 'Kiểm quỹ cả ngày', 'refund': 'Hoàn tiền cho khách', 'books': 'Ghi sổ kế toán'}
        steps = []
        for step in self.traces.get(oid, ()):
            label = labels.get(step.step, step.step)
            status = {'ok': 'ok', 'diverged': 'bad', 'pending': 'wait', 'missing': 'wait'}[step.status]
            notes = []
            if step.step in {'payment', 'carrier_collection'}:
                notes.append(info['payment_status'])
            if step.step == 'cash_drawer' and step.actual_vnd is not None and step.expected_vnd is not None:
                notes.append(f'Theo máy {vnd(step.expected_vnd)} · Thực đếm {vnd(step.actual_vnd)}')
                if status == 'bad':
                    notes.append('Chênh lệch của cả ngày, cần kiểm tra ca thu ngân')
            elif step.step == 'refund' and (balance := info['refund_balance']):
                if balance['status'] == 'unverified':
                    notes.append('Cần đối chiếu chứng từ thu và hoàn trước khi lập đề nghị')
                else:
                    notes.append(f"Đã hoàn {vnd(balance['settled_vnd'])} trên {vnd(balance['original_vnd'])}")
                    if balance['pending_vnd']:
                        notes.append(f"Đang chờ {vnd(balance['pending_vnd'])}, chưa lập lệnh mới")
                    elif balance['failed_refund_ids'] and balance['remaining_vnd']:
                        notes.append('Có lần hoàn thất bại, cần kiểm tra trước khi thử lại')
                    if balance['remaining_vnd']:
                        notes.append(f"Còn phải hoàn {vnd(balance['remaining_vnd'])}")
                    else:
                        notes.append('Đã hoàn đủ')
            elif step.step == 'carrier_remittance' and info['reported_remittance'] and info['money_state'] == 'short':
                notes.append('Hãng báo đã chuyển, cần khớp mã lô với sao kê ngân hàng')
                status = 'wait'
            elif step.step == 'books':
                notes.append({'ok': 'Đã ghi sổ', 'bad': 'Sổ chưa khớp', 'wait':
                              'Chờ ghi sổ' if step.status == 'pending' else 'Chưa đủ chứng từ ghi sổ'}[status])
            elif status == 'bad':
                if step.expected_vnd is not None:
                    expected_label = 'Phải hoàn' if step.step == 'refund' else 'Phải có'
                    notes.append(f'{expected_label} {vnd(step.expected_vnd)}')
                if step.step == 'bank' and not step.source_refs:
                    notes.append('Chưa có báo có')
                elif step.actual_vnd is not None:
                    notes.append(f'Thực có {vnd(step.actual_vnd)}')
                elif step.step == 'refund':
                    notes.append('Chưa có xác nhận hoàn tất')
                elif step.step in {'carrier_remittance', 'settlement', 'platform_settlement'}:
                    notes.append('Quá hạn, chưa có chứng từ chi trả')
            elif status == 'wait':
                if step.status == 'pending' and step.expected_vnd is not None and not notes:
                    notes.append(f'Chờ {vnd(step.expected_vnd)}')
                elif not notes:
                    notes.append('Chưa có chứng từ')
            elif step.actual_vnd is not None:
                notes.append(vnd(abs(step.actual_vnd) if step.step == 'carrier_fee' else step.actual_vnd))
            if step.step in {'settlement', 'platform_settlement'} and info['net_assumption']:
                notes.append(info['net_assumption'])
            steps.append(dict(step=step.step, label=label, status=status, date=self._dated(step, info),
                              note=' · '.join(x for x in notes if x), refs=list(step.source_refs)))
        return steps

    def _dated(self, step, info):
        if step.step == 'bank':
            return info['bank_date']
        source = {'order': 'ordered_at', 'carrier_collection': 'delivered_at',
                  'carrier_remittance': 'remitted_at'}.get(step.step)
        if source:
            value = info[source]
            return value[:10] if value else None
        rows = [self.records[ref] for ref in step.source_refs if ref in self.records]
        dates = []
        for record in rows:
            collection = record.collection
            if collection == 'payments':
                dates.append(_day(record.get('completed_at') or record.get('initiated_at')))
            elif collection == 'settlement_lines' and step.step in {'settlement', 'platform_settlement'}:
                batch = self.settlements.get(record.get('settlement_id'))
                if batch:
                    dates.append(_day(batch.get('paid_out_at') or batch.get('settlement_date')))
            elif collection == 'refunds':
                dates.append(_day(record.get('completed_at') or record.get('requested_at')))
            elif collection == 'ar_subledger':
                dates.append(_day(record.get('updated_at')))
            elif collection == 'cash_drawer_daily':
                dates.append(_day(record.get('business_date')))
        return max(filter(None, dates), default=None)

    def line(self, info, amount, *, refund=False, verification=False):
        """Dòng duy nhất thay đổi giữa các đơn trong biểu mẫu chung."""
        day = '/'.join(reversed((info['ordered_at'] or '')[:10].split('-')))
        label = 'số tiền cần xác minh' if verification else 'số tiền'
        parts = [f'- Đơn {info["order_id"]}', f'mã đối chiếu {info["partner_ref"]}' if info['partner_ref'] else '',
                 f'ngày {day}' if day else '', f'{label} {vnd(amount)}' if amount is not None else '']
        if refund:
            refs = [row['txn_ref'] or row['id'] for row in info['payments'] if row['status'] in CAPTURE_OK]
            parts += [info['method'], 'giao dịch ' + ', '.join(refs) if refs else 'cần xác minh giao dịch gốc']
            if balance := info.get('refund_balance'):
                if balance['status'] == 'pending':
                    parts.append('Đang chờ xác nhận hoàn, chưa lập lệnh mới')
                elif balance['status'] == 'open':
                    for part in balance['refund_allocations']:
                        if part['remaining_vnd']:
                            parts.append(f"Phần còn lại của {part['provider_txn_id']} {vnd(part['remaining_vnd'])}")
        return ' · '.join(x for x in parts if x)


def kind_of(case):
    """Loại chênh lệch theo câu hỏi của đề: chậm, mất, thừa hay lỗi ghi sổ."""
    if case.get('cod_cleared'):
        return 'Đã khớp tiền về'
    if case.get('reported_remittance'):
        return 'Chờ khớp lô chuyển tiền thu hộ'
    if case['customer_money']:
        return 'Thừa tiền của khách'
    if case['money_state'] == 'in_transit':
        return 'Đang về, còn trong hạn'
    if case['money_state'] == 'books_only':
        return {'TRANSFER_UNMATCHED': 'Khoản thu chờ gắn vào đơn',
                'ORDER_MAPPING_ERROR': 'Giao dịch gắn nhầm đơn'}.get(case['primary_code'], 'Lệch sổ kế toán')
    if case['primary_code'] in _LATE:
        return 'Chậm trả, đã quá hạn'
    if case['money_state'] == 'short':
        return 'Trả thiếu'
    if case['money_state'] in ('realized_loss', 'realized'):
        return 'Đã mất'
    return 'Chưa đủ dữ liệu'


def owner_of(case):
    if case['money_state'] == 'books_only':
        return 'Kế toán cửa hàng'
    if case['customer_money'] or case['primary_code'] == 'FALSE_PAYMENT_SUCCESS':
        return 'Bộ phận thanh toán'
    if case['primary_code'] == 'CASH_DRAWER_SHORT':
        return 'Quản lý ca'
    return partner_name(case['partner']) if case['partner'] else 'Cửa hàng'


def case_detail(book, release, case, proposal):
    """Phần hồ sơ theo đơn: thông tin, hành trình, chỗ kẹt, biểu mẫu."""
    adjustments = {}
    if case['case_key'].startswith('BOOKS-'):
        impacts = {item.impact_key: item for item in release.impact_items
                   if item.dimension in {Dim.ACCOUNTING, Dim.ALLOCATION, Dim.UNAPPLIED}}
        matching = [f for f in release.findings if f.code == case['primary_code'] and f.scope_id in book.orders]
        order_ids = sorted({f.scope_id for f in matching})
        for finding in matching:
            for key in finding.impact_keys:
                if key in impacts:
                    oid = finding.scope_id
                    adjustments[oid] = adjustments.get(oid, 0) + abs(impacts[key].amount_vnd)
    elif case['case_key'].startswith('BATCH-'):
        order_ids = [oid for oid in case['order_ids'] if oid in book.orders]
    else:
        order_ids = [case['case_key']] if case['case_key'] in book.orders else []
    orders = [info for info in (book.info(oid) for oid in order_ids) if info]
    party = owner_of(case)
    single = len(orders) == 1 and not case['case_key'].startswith(('BOOKS-', 'BATCH-'))
    if single and case['money_state'] == 'in_transit':
        party = orders[0]['carrier'] or partner_name(book.payment_provider(order_ids[0])) or 'Kế toán cửa hàng'
    for info in orders:
        if info['order_id'] in adjustments:
            info['adjustment_vnd'] = adjustments[info['order_id']]
    journey = book.journey(order_ids[0], party) if single else []
    stuck = next((step for step in journey if step['status'] == 'bad'), None)
    amount = case['amount_at_stake_vnd']
    verification = (proposal or {}).get('action_kind') == 'request_data' or (
        case['primary_code'] == 'FEE_OVERCHARGE' and any(o['net_assumption'] for o in orders)) or (
        not proposal and case['primary_code'] == 'PAYOUT_NETTING')
    if single and proposal and proposal['action_kind'] == 'claim':
        amount = proposal['recoverable_vnd']
    elif not proposal and case.get('penalty_vnd') and case['primary_code'] != 'PAYOUT_NETTING':
        # A mixed discrepancy isn't an amount the partner owes.
        verification = True
    lines = [book.line(info, amount if single else info.get('adjustment_vnd'), refund=case['customer_money'],
                       verification=verification)
             for info in orders]
    draft = (proposal or {}).get('draft_package') or {}
    letter = draft.get('message')
    if case.get('cod_cleared'):
        letter = 'Đã khớp tiền thu hộ. Không lập thêm yêu cầu cho khoản này.'
    elif case['primary_code'] == 'FEE_OVERCHARGE' and any(o['net_assumption'] for o in orders):
        letter = 'Vui lòng xác nhận loại thẻ và biểu phí áp dụng. Chỉ đối chiếu chứng từ, chưa yêu cầu hoàn phí.'
    elif (proposal or {}).get('action_kind') == 'request_data':
        letter = draft.get('message') or draft.get('body') or 'Vui lòng bổ sung chứng từ gốc để đối chiếu.'
    elif verification and case.get('penalty_vnd') and case['primary_code'] != 'PAYOUT_NETTING':
        letter = 'Vui lòng xác nhận chi tiết từng khoản khấu trừ và điều khoản áp dụng trước khi xác định số tiền cần xử lý.'
    elif case['primary_code'] == 'COD_NOT_REMITTED' and (
            case.get('evidence_hold') or any(info['reported_remittance'] for info in orders)):
        letter = None
    elif case.get('evidence_hold'):
        letter = 'Tạm dừng xử lý theo đề xuất cũ. Cần kiểm tra chứng từ gốc và lập lại đề xuất.'
    return dict(orders=orders, journey=journey,
                stuck=f'Kẹt ở bước {stuck["label"]}: {stuck["note"]}.' if stuck else '',
                kind='Chờ xác minh chứng từ' if verification else kind_of(case), owner_party=party,
                form=dict(party=party, lines=lines,
                          message=letter or form_message(
                              case['primary_code'], None if case['money_state'] == 'books_only' else party, book.shop)))
