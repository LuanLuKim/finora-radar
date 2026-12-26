"""Read one attached table for a complaint. A value that cannot be read stops the file with a reason, it is never guessed."""
from __future__ import annotations

import base64
import re
from datetime import datetime, timedelta, timezone

from .merchant_files import folded, table_of

VN = timezone(timedelta(hours=7))
MAX_ROWS = 2000
# source -> field: (column shown in the template, other accepted names, required)
_TXN = ('Mã giao dịch', ('txn_id', 'transaction id', 'mã bút toán'), True)
_AMOUNT = ('Số tiền', ('amount_vnd', 'amount', 'số tiền ghi nợ'), True)
_CHARGE = dict(txn_id=_TXN, account=('Tài khoản', ('account', 'số tài khoản'), True), amount_vnd=_AMOUNT,
               at=('Thời điểm', ('at', 'thời gian', 'thời gian giao dịch'), True), status=('Trạng thái', ('status',), True))
_BILL = ('Mã hóa đơn', ('invoice_id', 'hóa đơn'), True)
COLUMNS = {
    'LEDGER': _CHARGE, 'BANK': _CHARGE,
    'REVERSALS': dict(txn_id=_TXN, amount_vnd=_AMOUNT, status=(*_CHARGE['status'][:2], False),
                      refund_id=('Mã hoàn tiền', ('refund_id', 'mã hoàn'), False)),
    'ALLOCATION': dict(txn_id=_TXN, invoice_id=_BILL, period=('Kỳ', ('period', 'kỳ đối soát'), True)),
    'INVOICES': dict(txn_id=_TXN, invoice_id=_BILL, obligation_id=('Mã nghĩa vụ', ('obligation_id', 'nghĩa vụ'), False)),
}
STATUS = {'completed': ('hoantat', 'thanhcong', 'completed', 'success'), 'pending': ('dangcho', 'dangxuly', 'pending'),
          'failed': ('thatbai', 'failed', 'huy', 'dahuy')}


def template(source: str) -> str:
    return ','.join(label for label, _, _ in COLUMNS[source].values()) + '\n'


def period(text) -> str:
    found = re.fullmatch(r'(\d{4})-(\d{2})|(\d{1,2})/(\d{4})', text.strip()) if isinstance(text, str) else None
    year, month = (found[1] or found[4], int(found[2] or found[3])) if found else (None, 0)
    if not 1 <= month <= 12:
        raise ValueError('Kỳ phải có dạng 11/2026.')
    return f'{year}-{month:02d}'


def instant(text) -> str:
    """ISO with an offset, or day/month/year with a time read as Vietnam time. Always returned in Vietnam time."""
    text = text.strip() if isinstance(text, str) else ''
    try:
        if found := re.fullmatch(r'(\d{1,2})[/-](\d{1,2})[/-](\d{4})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?', text):
            day, month, year, hour, minute, second = (int(v or 0) for v in found.groups())
            return datetime(year, month, day, hour, minute, second, tzinfo=VN).isoformat()
        value = datetime.fromisoformat(text)
    except ValueError:
        value = None
    if value is None or value.tzinfo is None:
        raise ValueError('Thời điểm phải có cả ngày và giờ, ví dụ 18/11/2026 10:00:03.')
    return value.astimezone(VN).isoformat()


def amount(text: str) -> int:
    text = re.sub(r'\s*(đ|₫|vnd|đồng)$', '', text.strip(), flags=re.IGNORECASE)
    if not re.fullmatch(r'\d{1,15}|\d{1,3}(\.\d{3}){1,4}|\d{1,3}(,\d{3}){1,4}', text) or not (value := int(re.sub(r'\D', '', text))):
        raise ValueError('Số tiền phải là số nguyên dương, ví dụ 500.000.')
    return value


def _status(text: str) -> str:
    for name, words in STATUS.items():
        if folded(text) in words:
            return name
    raise ValueError('Trạng thái phải là Hoàn tất, Đang chờ hoặc Thất bại.')


def _cell_time(text: str) -> str:
    """Excel cells carry no offset. These files are Vietnamese exports, so a bare time is Vietnam time."""
    return instant(f'{text}+07:00' if re.fullmatch(r'\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?', text) else text)


def _cell_period(text: str) -> str:
    return period(text[:7] if re.fullmatch(r'\d{4}-\d{2}-\d{2}(T00:00:00)?', text) else text)


READ = dict(amount_vnd=amount, at=_cell_time, status=_status, period=_cell_period)


def read(source: str, data: str, sheet: str | None = None) -> list[dict]:
    if source not in COLUMNS:
        raise ValueError('Loại nguồn không đúng.')
    try:
        raw = base64.b64decode(data, validate=True)
    except (TypeError, ValueError):
        raise ValueError('Thiếu tệp hoặc tệp không hợp lệ.') from None
    headers, rows, _ = table_of(raw, sheet)
    places, names = {}, [folded(h) for h in headers]
    for field, (label, others, needed) in COLUMNS[source].items():
        found = [i for i, name in enumerate(names) if name in {folded(v) for v in (label, field, *others)}]
        if len(found) > 1 or (needed and not found):
            raise ValueError(f'Cần đúng một cột "{label}".')
        if found:
            places[field] = found[0]
    out, rows = [], [r for r in rows if any(r)]
    if len(rows) > MAX_ROWS:
        raise ValueError(f'Tối đa {MAX_ROWS} dòng cho mỗi tệp.')
    for number, row in enumerate(rows, 2):
        fields = {}
        for field, place in places.items():
            value, (label, _, needed) = row[place] if place < len(row) else '', COLUMNS[source][field]
            if not value and needed:
                raise ValueError(f'Dòng {number}: thiếu "{label}".')
            if field == 'refund_id' and len(value) > 120:
                raise ValueError(f'Dòng {number}: mã hoàn tiền quá dài.')
            try:
                fields[field] = READ[field](value) if field in READ else value[:120]
            except ValueError as exc:
                raise ValueError(f'Dòng {number}: {exc}') from None
        if source == 'INVOICES' and not fields.get('obligation_id'):
            fields['obligation_id'] = fields['invoice_id']         # one bill is one duty unless the file says otherwise
        out.append(fields)
    return out
