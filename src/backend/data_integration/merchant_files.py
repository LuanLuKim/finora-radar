"""Input adapter for incremental merchant exports. No order diagnosis or payment instructions."""
from __future__ import annotations

import base64
import csv
import io
import re
import unicodedata
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from backend.common.canonical import digest
from .models import Record, SourceRef
from .normalization import FieldError, extract_tokens, parse_value
from .profiles import BTC_PROFILE, DATE, INSTANT, VND, FieldSpec
from .workbooks import MAX_FILE_BYTES, read_sheets

SOURCES = {
    'bank_statement': 'Sao kê ngân hàng',
    'sales_orders': 'Đơn bán hàng',
    'payments': 'Giao dịch thanh toán',
    'refunds': 'Hoàn tiền',
    'cod_shipments': 'Vận đơn thu hộ',
    'settlements': 'Lô quyết toán',
    'settlement_lines': 'Chi tiết bảng kê sàn, cổng',
    'ar_subledger': 'Sổ công nợ',
    'cash_drawer_daily': 'Kiểm quỹ tiền mặt',
}
LABELS = {
    'refund_id': 'Mã hoàn', 'provider_refund_id': 'Mã hoàn đối tác', 'requested_at': 'Thời điểm yêu cầu',
    'merchant_id':'Mã cửa hàng', 'booking_date':'Ngày hạch toán', 'statement_line_id':'Mã dòng sao kê',
    'bank_name':'Ngân hàng','bank_ref':'Mã tham chiếu','end_to_end_id':'Mã đối soát liên ngân hàng',
    'value_date':'Ngày giá trị','transaction_at':'Thời điểm giao dịch','amount_vnd':'Số tiền','balance_after_vnd':'Số dư cuối','description':'Nội dung',
    'order_id':'Mã đơn','channel_code':'Kênh','channel_order_ref':'Mã đơn trên kênh','order_time':'Ngày đặt',
    'fulfillment_status':'Trạng thái giao hàng','currency':'Loại tiền','gmv_vnd':'Giá trị hàng',
    'customer_payable_vnd':'Khách phải trả','seller_basis_vnd':'Cơ sở tính phí','payment_id':'Mã thanh toán',
    'provider_code':'Đối tác','method_code':'Phương thức','status':'Trạng thái','initiated_at':'Thời điểm tạo',
    'completed_at':'Thời điểm hoàn tất','provider_txn_id':'Mã giao dịch đối tác','fee_vnd':'Phí',
    'net_vnd':'Thực nhận','carrier':'Đơn vị vận chuyển','shipment_id':'Mã kiện','tracking_no':'Mã vận đơn',
    'picked_at':'Ngày lấy hàng','delivered_at':'Ngày giao hàng','remittance_status':'Trạng thái chuyển COD',
    'remitted_at':'Thời điểm chuyển COD','cod_amount_vnd':'Tiền thu hộ','carrier_fee_vnd':'Phí thu hộ',
    'expected_remit_date':'Ngày hẹn chuyển','settlement_id':'Mã lô','settlement_date':'Ngày quyết toán',
    'bank_reference':'Tham chiếu ngân hàng','line_id':'Mã dòng','line_type':'Loại khoản',
    'bank_booked_vnd':'Đã ghi ngân hàng','open_ar_vnd':'Phải thu còn lại','updated_at':'Cập nhật lúc',
    'business_date':'Ngày kinh doanh','expected_cash_vnd':'Tiền mặt dự kiến','counted_cash_vnd':'Thực đếm',
    'variance_vnd':'Chênh lệch quỹ','paid_out_at':'Thời điểm chi trả',
}
EXTRA = {
    'refunds': {'payment_id', 'provider_refund_id'},
    'sales_orders': {'customer_payable_vnd','fulfillment_status','seller_basis_vnd'},
    'payments': {'order_id','channel_code'},
    'settlements': {'settlement_date'}, 'cod_shipments': {'order_id','remittance_status'},
    'ar_subledger': {'updated_at'}, 'cash_drawer_daily': {'expected_cash_vnd','counted_cash_vnd','variance_vnd'}
}
ALIASES = {
    'refund_id': ['mã hoàn tiền'], 'provider_refund_id': ['mã hoàn nhà cung cấp'],
    'requested_at': ['thời điểm yêu cầu hoàn'],
    'merchant_id':['shop id','store id','merchant code','shop code','mã shop','mã doanh nghiệp','mã đơn vị','mã merchant'],
    'order_id':['mã đơn hàng','order number','số hiệu đơn hàng','order no'],
    'credit_vnd':['credit','credit amount','phát sinh có','tiền vào','số tiền ghi có'],
    'debit_vnd':['debit','debit amount','phát sinh nợ','tiền ra','số tiền ghi nợ'],
    'amount_vnd':['amount','số tiền giao dịch','số tiền vnd','giá trị giao dịch'],
    'booking_date':['ngày giao dịch','ngày ghi sổ','posting date','transaction date','ngày vào sổ'],
    'transaction_at':['thời gian giao dịch','giờ giao dịch','transaction time','transaction datetime'],
    'description':['nội dung giao dịch','diễn giải','chi tiết giao dịch'],
    'statement_line_id':['mã bút toán','transaction id','mã giao dịch','số bút toán'],
    'bank_ref':['số tham chiếu','reference','ref no','số tham chiếu ngân hàng'],
    'balance_after_vnd':['số dư sau giao dịch','số dư sau bút toán'],
    'cod_amount_vnd':['tiền cod','cod','giá trị thu hộ','số tiền thu hộ','tiền thu hộ cod'],
    'carrier':['hãng vận chuyển','đơn vị giao nhận'], 'carrier_fee_vnd':['phí thu hộ cod','cước thu hộ'],
    'tracking_no':['vận đơn','mã vận chuyển','số vận đơn','tracking number'],
    'provider_txn_id':['transaction id','mã giao dịch','mã giao dịch cổng','provider transaction id'],
    'net_vnd':['số tiền thực nhận','sau phí','số tiền ròng','giá trị sau phí'],
    'settlement_id':['mã đợt trả tiền','mã đối soát','mã lô đối soát','mã kỳ quyết toán','settlement batch id'],
    'settlement_date':['ngày lập bảng kê quyết toán','ngày chốt đối soát'],
    'bank_reference':['số tham chiếu ngân hàng'],
    'gross_credit_vnd':['tổng phát sinh có'], 'gross_debit_vnd':['tổng phát sinh nợ'],
    'line_id':['mã dòng bảng kê'], 'line_type':['loại dòng đối soát'],
    'channel_order_ref':['số đơn trên sàn'], 'customer_payable_vnd':['số tiền khách phải trả'],
    'order_time':['thời điểm đặt hàng'], 'fulfillment_status':['tình trạng giao hàng'],
    'payment_id':['mã phiếu thanh toán'], 'method_code':['hình thức thanh toán'],
    'fee_vnd':['phí giao dịch','phí thanh toán'], 'completed_at':['thời gian hoàn tất'],
    'open_ar_vnd':['công nợ còn phải thu'], 'fee_booked_vnd':['phí đã hạch toán'],
    'bank_booked_vnd':['đã ghi sổ ngân hàng'], 'counted_cash_vnd':['tiền mặt kiểm đếm'],
    'expected_cash_vnd':['tiền mặt theo sổ'], 'business_date':['ngày bán hàng'],
}
VIETNAM = timezone(timedelta(hours=7))


def folded(value):
    text = unicodedata.normalize('NFD', value.strip().casefold().replace('đ', 'd'))
    return re.sub('[^a-z0-9]', '', text)


def read_table(item):
    if not isinstance(item, dict) or item.get('source') not in SOURCES:
        raise ValueError('Chọn loại nguồn cho mỗi tệp.')
    try:
        raw = base64.b64decode(item['data'], validate=True)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('Thiếu tệp hoặc dữ liệu tệp không hợp lệ.') from exc
    headers, rows, sheets = table_of(raw, item.get('sheet'))
    if len(matches('merchant_id', LABELS['merchant_id'], headers)) > 1:
        raise ValueError('Có nhiều cột mã cửa hàng. Kiểm tra và giữ một cột định danh duy nhất.')
    return headers, rows, sheets


def table_of(raw, sheet=None):
    if not 0 < len(raw) <= MAX_FILE_BYTES:
        raise ValueError('Mỗi tệp phải có dữ liệu và không vượt quá 2 MB.')
    sheets = []
    if raw.startswith(b'PK'):
        book = read_sheets(raw)
        sheets = list(book)
        page = sheet or sheets[0]
        if page not in book:
            raise ValueError('Trang tính không còn trong tệp.')
        rows = book[page]
    else:
        try:
            stream = io.StringIO(raw.decode('utf-8-sig'), newline='')
            first = stream.readline()
            stream.seek(0)
            sep = max(',;\t', key=first.count)
            rows = []
            for row in csv.reader(stream, delimiter=sep, strict=True):
                if len(rows) >= 10001 or len(row) > 128:
                    raise ValueError('Tách tệp còn tối đa 10.000 dòng, 128 cột.')
                rows.append([v.strip() for v in row])
        except (UnicodeError, csv.Error) as exc:
            raise ValueError('Tệp phải là Excel .xlsx hoặc CSV UTF-8, có tiêu đề ở dòng đầu.') from exc
    if not rows or not rows[0]:
        raise ValueError('Không tìm thấy tiêu đề ở dòng đầu.')
    headers = rows[0].copy()
    while headers and not headers[-1]:
        headers.pop()
    if not headers or any(not h or len(h)>100 for h in headers) or len(set(headers)) != len(headers):
        raise ValueError('Tên cột phải khác nhau, không trống và tối đa 100 ký tự.')
    if any(any(row[len(headers):]) for row in rows[1:]):
        raise ValueError('Có ô dữ liệu chưa có tiêu đề.')
    # A header-only export can attest a quiet period, but only with explicit confirmation at preview.
    return headers, rows[1:] if any(any(row) for row in rows[1:]) else [], sheets


def schema(source):
    spec = BTC_PROFILE.spec(source)
    must = EXTRA.get(source, set())
    fields = [dict(key=f.name, label=LABELS.get(f.name, f.name), type=f.type,
                 required=bool(f.required or f.name in must)) for f in spec.fields if not f.pii]
    if source == 'bank_statement':
        fields.extend([dict(key='credit_vnd', label='Ghi có', type=VND, required=False),
                       dict(key='debit_vnd', label='Ghi nợ', type=VND, required=False)])
    return fields


def mapping_key(source, headers):
    return digest([source, headers, BTC_PROFILE.mapping_version])


def matches(key, label, headers):
    options = {folded(x) for x in [key, label, *ALIASES.get(key, [])]}
    return [i for i, h in enumerate(headers) if folded(h) in options]


def guess(source, headers):
    result = {}
    for field in schema(source):
        key = field['key']
        choices = matches(key, field['label'], headers)
        if len(choices) == 1 and choices[0] not in result.values():
            result[key] = choices[0]
    return result


def parse(raw, field):
    if not raw:
        return None
    if field.type == VND and re.fullmatch(r'-?\d{1,3}([., ])\d{3}(?:\1\d{3})*',raw):
        raw = re.sub(r'[., ]','',raw)
    if field.type in (DATE,INSTANT):
        if '/' in raw:
            for fmt in ('%d/%m/%Y %H:%M:%S','%d/%m/%Y %H:%M','%d/%m/%Y'):
                try:
                    raw = datetime.strptime(raw,fmt).isoformat()
                    break
                except ValueError:
                    pass
        stamp = datetime.fromisoformat(raw)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=VIETNAM)
        return stamp.astimezone(VIETNAM) if field.type == INSTANT else stamp.astimezone(VIETNAM).date()
    value = parse_value(raw,field.type)
    if type(value) == int and abs(value) > 9_000_000_000_000_000:
        raise ValueError('Số vượt giới hạn.')
    return value


def to_fields(spec, mapping, row, mid, cutoff):
    fields = {}
    if spec.name == 'bank_statement' and 'credit_vnd' in mapping:
        def side(key):
            idx = mapping[key]
            raw = row[idx] if idx < len(row) else ''
            return parse(raw, FieldSpec(key, VND)) or 0
        try:
            credit, debit = side('credit_vnd'), side('debit_vnd')
        except (KeyError, ValueError, FieldError) as exc:
            raise ValueError('Kiểm tra lại cột ghi có và ghi nợ.') from exc
        if min(credit, debit) < 0 or bool(credit) == bool(debit):
            raise ValueError('Mỗi dòng sao kê phải có đúng một số tiền dương ở ghi có hoặc ghi nợ.')
        fields['amount_vnd'] = credit - debit
    for field in spec.fields:
        if field.name not in mapping:
            continue
        i = mapping[field.name]
        raw = row[i].strip() if i < len(row) else ''
        try:
            value = parse(raw,field)
        except (ValueError,FieldError, OverflowError) as exc:
            raise ValueError(f"{LABELS.get(field.name, field.name)} sai định dạng ({field.type}).") from exc
        if field.name == spec.time_field and value and (
            value > (cutoff if isinstance(value,datetime) else cutoff.date())
        ):
            raise ValueError('Ngày chứng từ sau ngày chốt.')
        if isinstance(value,datetime) and value > cutoff and field.name not in ('promise_deliver_by',):
            raise ValueError('Mốc phát sinh thực tế sau ngày chốt.')
        fields[field.name] = value
    for f in schema(spec.name):
        if f['required'] and fields.get(f['key']) is None:
            raise ValueError('Thiếu ' + f['label'] + '.')
    if fields.get('merchant_id') != mid:
        raise ValueError('Mã cửa hàng khác cửa hàng đang mở.')
    for key in spec.key_fields:
        if '|' in str(fields[key]) or len(str(fields[key])) > 100:
            raise ValueError('Mã chứng từ có ký tự không hợp lệ hoặc quá dài.')
    if spec.name == 'sales_orders':
        if fields['currency'] != 'VND' or min(fields[k] for k in ('customer_payable_vnd','gmv_vnd','seller_basis_vnd')) < 0:
            raise ValueError('Cần đối chiếu lại loại tiền VND và giá trị đơn.')
        if fields['fulfillment_status'] not in ('delivered','cancelled','in_transit','returned'):
            raise ValueError('Trạng thái giao hàng không được hỗ trợ.')
    if spec.name == 'payments':
        if fields['status'] not in ('success','collected_by_carrier','failed','pending','held','partial') or fields['amount_vnd'] < 0:
            raise ValueError('Trạng thái hoặc số tiền thanh toán không hợp lệ.')
        if fields['method_code'] not in ('CASH','COD','VIETQR','TRANSFER','QR_GATEWAY','ESCROW','CARD','EWALLET'):
            raise ValueError('Chưa hỗ trợ phương thức thanh toán này.')
    if spec.name == 'refunds':
        validate_refund(fields)
    if spec.name == 'cod_shipments' and (fields['remittance_status'] not in ('pending','remitted')
                                         or fields['cod_amount_vnd'] < 0):
        raise ValueError('Trạng thái hoặc số tiền thu hộ không hợp lệ.')
    if spec.name == 'cash_drawer_daily' and fields['counted_cash_vnd']-fields['expected_cash_vnd'] != fields['variance_vnd']:
        raise ValueError('Chênh lệch quỹ không bằng thực đếm trừ dự kiến.')
    return fields


def validate_refund(fields):
    status = fields['status']
    requested, completed = fields.get('requested_at'), fields.get('completed_at')
    if status not in ('pending', 'completed', 'failed') or fields['amount_vnd'] <= 0:
        raise ValueError('Trạng thái hoặc số tiền hoàn không hợp lệ.')
    if status == 'pending' and not requested or status == 'completed' and not completed:
        raise ValueError('Thiếu thời điểm yêu cầu hoặc hoàn tất khoản hoàn.')
    if completed and (status != 'completed' or requested and completed < requested):
        raise ValueError('Thời điểm hoàn tất không phù hợp với yêu cầu hoàn.')


_ALIAS = 'PAYMENT_ALIAS:'


def payment_aliases(payments, merchant_id):
    return {rule.removeprefix(_ALIAS): row.key
            for row in payments if row.merchant_id == merchant_id
            for rule in row.transforms if rule.startswith(_ALIAS)}


def build_row(spec, fields, mid, sha, locator, old):
    key = '|'.join(str(fields[k]) for k in spec.key_fields)
    values = {field.name:None for field in spec.fields} if not old else dict(old.fields)
    values.update(fields)
    if old and values == old.fields:
        return old
    tokens = [token for field in spec.fields if field.tokens for token in extract_tokens(values.get(field.name))]
    return Record(spec.name, key, mid, values, SourceRef('merchant_files',spec.name,key,mid,sha,locator,
                  'merchant@1'), transforms=old.transforms if old and spec.name == 'payments' else (),
                  tokens=tuple(dict.fromkeys(tokens)), revision=old.revision + 1 if old else 1)


class PaymentNotifications:
    """Distinguish replayed provider captures from distinct charges in one merchant import."""

    def __init__(self, records, merchant_id):
        self.aliases = payment_aliases(records, merchant_id)
        self._by_transaction = {}
        for record in records:
            if record.merchant_id == merchant_id:
                self._remember(record)

    def _remember(self, record):
        if txn := record.get('provider_txn_id'):
            self._by_transaction.setdefault((record.get('provider_code'), txn), {})[record.key] = record

    def bind_alias(self, alias, original):
        if alias in self.aliases:
            if not original or self.aliases[alias] != original.key:
                raise ValueError('Mã thông báo đã gắn với giao dịch khác.')
        elif original:
            self.aliases[alias] = original.key
            return replace(original, transforms=(*original.transforms, _ALIAS + alias))
        return original

    def check(self, record):
        """Return the canonical notification for a replay. Pending -> terminal events still reach C02."""
        txn = record.get('provider_txn_id')
        related = self._by_transaction.get((record.get('provider_code'), txn), {})
        original = None
        for old in related.values():
            if old.key == record.key:
                continue
            same_status = old.get('status') == record.get('status')
            fields = ('order_id', 'method_code', 'channel_code', 'amount_vnd', 'provider_order_ref')
            if same_status:
                fields += ('fee_vnd', 'net_vnd', 'completed_at')
            if (any(old.get(k) is not None and record.get(k) is not None and old.get(k) != record.get(k)
                    for k in fields) or not same_status and
                    not {old.get('status'), record.get('status')}.intersection({'held', 'pending'})):
                raise ValueError('Trùng mã giao dịch đối tác nhưng khác thông tin. Xác minh trên cổng trước khi nhập.')
            if same_status:
                original = old
        if not original:
            self._remember(record)
        return original


class RefundIndex:
    """Scope an external refund to the provider of its verified capture, within one merchant."""

    def __init__(self, merchant_id, payments, refunds):
        self.aliases = payment_aliases(payments, merchant_id)
        self.payments = {p.key: p for p in payments if p.merchant_id == merchant_id}
        self.by_ref = {}
        for row in refunds:
            if row.merchant_id == merchant_id:
                self.remember(row)

    def remember(self, row):
        payment = self.payments.get(row.get('payment_id'))
        provider = payment and payment.get('provider_code')
        self.by_ref.setdefault((provider, row.get('provider_refund_id')), {})[row.key] = row

    def resolve(self, fields):
        payment = self.payments.get(fields['payment_id'])
        if not payment or not payment.get('provider_code') or not payment.get('order_id'):
            raise ValueError('Không xác định được thanh toán và đối tác trong cửa hàng.')
        if fields.get('order_id') and fields['order_id'] != payment.get('order_id'):
            raise ValueError('Đơn hoàn tiền không khớp giao dịch gốc.')
        ref = fields['provider_refund_id']
        matches = self.by_ref.get((payment.get('provider_code'), ref), {})
        if len(matches) > 1 or self.by_ref.get((None, ref)):
            raise ValueError('Mã hoàn mơ hồ. Cần xác minh giao dịch và đối tác.')
        return payment, next(iter(matches.values()), None)

    def check(self, record):
        validate_refund(record.fields)
        payment, old = self.resolve(record.fields)
        captured = payment.get('completed_at') or payment.get('initiated_at')
        if (payment.get('status') not in ('success', 'collected_by_carrier') or not captured
                or any(at and at < captured for at in (record.get('requested_at'), record.get('completed_at')))):
            raise ValueError('Khoản hoàn cần gắn với lần thu có trước tại cửa hàng.')
        if not old or old.key == record.key:
            self.remember(record)
            return False
        if any(old.get(k) != record.get(k) for k in
               ('payment_id', 'amount_vnd', 'status', 'requested_at', 'completed_at', 'reason_code', 'reason_text')):
            raise ValueError('Trùng mã hoàn đối tác nhưng khác giao dịch, số tiền hoặc nội dung.')
        return True
