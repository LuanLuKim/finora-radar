"""Read one complete version of a statement. Only its own earlier lines may be withdrawn."""
from base64 import b64decode
from collections.abc import Collection, Mapping

from backend.common.canonical import digest
from backend.common.discrepancy import AUTHORITY, Event, money_key

from . import complaint_sources as tables
from .merchant_files import LABELS, folded, table_of

FIELDS = {'doc_type', 'doc_key', 'file_name', 'data', 'issued_at'}
LETTERS = {'CUSTOMER', 'NOTE'}
TYPES = {'PARTNER_STATEMENT', 'BANK', 'REFUND_LEDGER', 'BOOKS'} | LETTERS
COLUMNS = {k: LABELS[k] for k in ('order_id', 'line_id', 'line_type', 'amount_vnd', 'status')}
COLUMNS['at'] = 'Thời điểm'
COLUMNS['reference'] = LABELS['bank_ref']
CAUSE = dict(payment_fee='FEE', commission='FEE', shipping_fee='FEE', withholding='FEE',
             refund='REFUND', adjustment='ADJUSTMENT', voucher='VOUCHER', not_due='NOT_DUE',
             held='PARTNER_OWES', cod_pending='COD_NOT_REMITTED', missing_entry='MISSING_ENTRY')


def _lines(headers, rows):
    columns = {}
    for key, label in COLUMNS.items():
        places = [i for i, name in enumerate(headers) if folded(name) in (folded(label), folded(key))]
        if key == 'reference' and not places:
            continue
        if len(places) != 1:
            raise ValueError(f'Cần đúng một cột "{label}".')
        columns[key] = places[0]
    if len(columns) != len(headers):
        raise ValueError('Chứng từ có cột ngoài mẫu.')
    for number, cells in enumerate(rows, 2):
        if any(cells):
            yield number, {k: cells[i].strip() if i < len(cells) else '' for k, i in columns.items()}


def _credits(headers, rows, period, doc_id, received):
    required = {'Mã giao dịch', 'Số tiền', 'Mã đối chiếu', 'Ngày giao dịch'}
    if not period or not required.issubset(headers):
        raise ValueError('Cần mã kỳ, ngày giao dịch, mã giao dịch, số tiền và mã đối chiếu.')
    for cells in rows:
        line = dict(zip(headers, cells))
        key = line.get('Mã giao dịch')
        if not key or line.get('Mã đối chiếu') != period:
            continue
        value = line.get('Số tiền', '')
        if value.startswith('-') or value == '0':
            continue
        amount = tables.amount(value.removeprefix('+'))
        at = tables.READ['at'](line.get('Ngày giao dịch', ''))
        yield Event(digest([doc_id, key, amount, at]), 'credit', '', amount, 'BANK', at, received,
                    covers=key, doc_id=doc_id, line_type='paid_later')


def to_events(doc: Mapping, order_ids: Collection[str], previous: Mapping | None, *,
              period: str = '', cancellations: set | None = None) -> tuple[list[Event], list[dict]]:
    source = doc.get('doc_type')
    if not isinstance(source, str) or source not in TYPES:
        raise ValueError('Loại chứng từ không hợp lệ.')
    if previous and (previous['doc_type'], previous['doc_key']) != (source, doc['doc_key']):
        raise ValueError('Không đổi loại của chứng từ đã nạp.')
    issued = tables.instant(doc.get('issued_at'))
    received = doc.get('received_at', issued)
    try:
        raw = b64decode(doc.get('data'), validate=True)
    except (TypeError, ValueError):
        raise ValueError('Dữ liệu chứng từ phải là base64.') from None
    doc_id = doc.get('doc_id') or digest([doc['doc_key'], source, issued, doc['data']])
    if source in LETTERS:
        try:
            text = raw.decode('utf-8-sig').strip()
        except UnicodeError:
            raise ValueError('Thư phải là văn bản UTF-8.') from None
        if not text:
            raise ValueError('Thư không có nội dung.')
        if previous and previous['data'] == doc['data']:
            return [], []
        return [Event(digest([doc_id, 'dispute']), 'dispute', '', 0, source, issued, received, doc_id=doc_id)], []

    old = []
    if previous:
        if 'claims' in previous:
            old = [Event(**e) for e in previous['claims']]
        else:
            old = to_events(previous, order_ids, None, period=period)[0]
    headers, rows, sheets = table_of(raw)
    if len(sheets) > 1:
        raise ValueError('Chỉ dùng một trang tính cho mỗi chứng từ.')
    bank = source == 'BANK' and 'Mã đối chiếu' in headers
    prior = {(e.order_id, e.cause, e.covers, e.amount_vnd, e.at, e.reference, e.line_type): e for e in old}
    events, leads, wanted = [], [], set(order_ids)
    seen, completed, cancelled = set(), set(), set()
    if bank:
        for event in _credits(headers, rows, period, doc_id, received):
            signature = ('', '', event.covers, event.amount_vnd, event.at, '', event.line_type)
            if signature not in prior and signature not in seen:
                events.append(event)
            seen.add(signature)
    for number, line in (() if bank else _lines(headers, rows)):
        order, key = line['order_id'], line['line_id']
        cause = CAUSE.get(line['line_type'])
        status = folded(line['status'])
        failed = status in tables.STATUS['failed'] or status in ('cancelled', 'canceled', 'tuchoi', 'declined', 'rejected')
        reason = None
        if not order or not key:
            reason = 'MISSING_ID'
        elif order not in wanted:
            reason = 'OTHER_ORDER'
        elif not cause or source not in AUTHORITY[cause]:
            reason = 'UNSUPPORTED_LINE'
        elif not failed and status not in tables.STATUS['completed']:
            reason = 'UNCONFIRMED'
        if reason:
            leads.append(dict(doc_id=doc_id, row=number, reason=reason, fields=line))
            continue
        value = line['amount_vnd']
        reference = line.get('reference', '')
        line_type = line['line_type']
        try:
            at = tables.READ['at'](line['at']) if reference or not failed else ''
            payment = order, money_key(cause, order, key, reference, line_type, at)
            if failed:
                cancelled.add(payment)
                continue
            amount = tables.amount(value[1:]) if value.startswith('-') else -tables.amount(value.removeprefix('+'))
        except ValueError as exc:
            raise ValueError(f'Dòng {number}: {exc}') from None
        completed.add(payment)
        signature = (order, cause, key, amount, at, reference, line_type)
        if signature in seen:
            continue
        seen.add(signature)
        if signature not in prior:
            identity = signature if reference else signature[:5]
            events.append(Event(digest([doc_id, identity]), 'assert', cause, amount, source, at, received,
                                covers=key, doc_id=doc_id, order_id=order, reference=reference, line_type=line_type))
    if cancellations is not None:
        cancellations.update(cancelled)
    if completed & cancelled:
        raise ValueError('Một dòng vừa hủy vừa hoàn tất trong cùng chứng từ.')
    for signature, event in prior.items():
        if signature not in seen:
            events.append(Event(digest([doc_id, 'withdraw', event.event_id]), 'withdraw', '', 0,
                                source, issued, received, refers=event.event_id, doc_id=doc_id, order_id=event.order_id))
    return events, leads
