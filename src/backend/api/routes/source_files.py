"""Store original table columns separately from the normalized reconciliation model."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import base64
import re

from backend.data_integration.merchant_files import LABELS, SOURCES, matches, read_table
from backend.data_integration.workbooks import MAX_FILE_BYTES, read_sheets
from backend.data_integration.table_archive import archive
from backend.governance.authz import require
from backend.shared_state.locking import merchant_lock
from ..source_import import _auto_headers, inspect_auto
from . import HttpError


def _sort_value(value):
    value = value.strip()
    if re.fullmatch(r'-?\d{1,3}([., ])\d{3}(?:\1\d{3})*', value):
        value = re.sub(r'[., ]', '', value)
    if re.fullmatch(r'-?\d{1,22}([.,]\d{1,6})?', value):
        return 0, Decimal(value.replace(',', '.'))
    if re.fullmatch(r'\d\d?/\d\d?/\d{4}', value):
        try:
            value = datetime.strptime(value, '%d/%m/%Y').date().isoformat()
        except ValueError:
            pass
    return 1, value.casefold()


def _columns(item, mid):
    if not isinstance(item, dict) or set(item) != {'data'} or not isinstance(item['data'], str):
        raise ValueError('Hãy chọn một tệp Excel hoặc CSV.')
    raw = base64.b64decode(item['data'], validate=True)
    if not 0 < len(raw) <= MAX_FILE_BYTES:
        raise ValueError('Tệp trống hoặc vượt 2 MB.')
    sheet = None
    if raw.startswith(b'PK'):
        book = read_sheets(raw)
        sheets = [name for name, rows in book.items() if matches(
            'merchant_id', LABELS['merchant_id'], _auto_headers(rows[0]))]
        if len(sheets) > 1 or (not sheets and len(book) != 1):
            raise ValueError('Nhiều trang dữ liệu. Tách mỗi bảng thành một tệp để bảo toàn đúng phạm vi.')
        sheet = sheets[0] if sheets else next(iter(book))
    headers, rows, _ = read_table(dict(item, source=next(iter(SOURCES)), sheet=sheet))
    normalized = _auto_headers(headers)
    shops = matches('merchant_id', LABELS['merchant_id'], normalized)
    if len(shops) > 1:
        raise ValueError('Có nhiều cột mã cửa hàng. Giữ một cột duy nhất.')
    values = []
    for line, row in enumerate(rows, 2):
        if not any(row):
            continue
        if shops and (len(row) <= shops[0] or row[shops[0]].strip() != mid):
            raise ValueError(f'Dòng {line} thiếu mã cửa hàng hoặc thuộc cửa hàng khác. Tách tệp theo cửa hàng.')
        if any(code.upper() != mid.upper() for cell in row for code in re.findall(r'\bMCH-\d+\b', cell, re.I)):
            raise ValueError(f'Dòng {line} chứa mã của cửa hàng khác. Kiểm tra lại tệp.')
        values.append(row[:len(headers)] + [''] * max(0, len(headers)-len(row)))
    if not values:
        raise ValueError('Tệp chưa có dòng dữ liệu.')
    return sha256(mid.encode() + b'\0' + raw).hexdigest(), headers, values, sheet


def _file(api, mid, principal, body):
    if set(body) != {'filename', 'file'} or not isinstance(body['filename'], str):
        raise ValueError('Thiếu tên tệp.')
    name = body['filename'].strip()
    if not re.fullmatch(r'[^\\/\x00-\x1f]{1,150}\.(?:xlsx|csv)', name, re.I):
        raise ValueError('Tên tệp không hợp lệ. Chọn Excel .xlsx hoặc CSV.')
    key, headers, rows, sheet = _columns(body['file'], mid)
    try:
        info = inspect_auto(api, mid, body['file'])
        mapping = set(info['mapping'].values())
        reason = ''
    except ValueError as exc:
        info, mapping = {}, set()
        reason = str(exc) if str(exc) and str(exc)[0].isupper() else 'Chưa nhận diện được các cột để đối soát.'
    record = dict(merchant_id=mid, id=key, filename=name, sheet=sheet, headers=headers, count=len(rows),
                  source=info.get('source'), source_name=info.get('name'), issue=reason,
                  extra=[i for i in range(len(headers)) if i not in mapping],
                  received_at=datetime.now(timezone.utc).isoformat())
    store = api.workflow.store
    with merchant_lock(mid):
        latest = api.principal(principal.account_id)
        require(latest, mid, 'investigate')
        if not latest.explicit or latest.account_id != principal.account_id:
            raise PermissionError('session changed')
        return archive(store, mid, latest.account_id, record, rows)


def routes(api):
    def handle(match, query, body, principal):
        mid = match[0]
        if not principal or not principal.explicit:
            raise PermissionError('explicit session required')
        require(principal, mid, 'investigate')
        store = api.workflow.store
        if body:
            raise HttpError(400, 'invalid input')
        if len(match) == 1:
            files = [x['payload'] for x in store.list('Z1', 'table_file', mid)]
            return dict(merchant_id=mid, files=sorted(files, key=lambda r: r['received_at'], reverse=True))
        if not re.fullmatch('[a-f0-9]{64}', match[1]):
            raise HttpError(404, 'not found')
        record = store.get('Z1', 'table_file', mid, match[1])
        if not record or record['merchant_id'] != mid:
            raise HttpError(404, 'not found')
        try:
            page = max(1, int(query.get('page', ['1'])[0]))
        except (ValueError, TypeError):
            raise HttpError(400, 'invalid page') from None
        needle = query.get('q', [''])[0].strip().casefold()
        direction = query.get('dir', ['asc'])[0]
        if (len(needle) > 160 or set(query) - {'page','q','column','sort','dir'}
                or direction not in ('asc','desc')):
            raise HttpError(400, 'invalid filter')
        def column(name):
            if name not in query:
                return None
            raw = query[name][0]
            if not re.fullmatch('[0-9]{1,3}', raw) or int(raw) >= len(record['headers']):
                raise HttpError(400, 'invalid column')
            return int(raw)
        selected, order = column('column'), column('sort')
        rows = store.get('Z1', 'table_values', mid, match[1])['rows']
        if needle:
            rows = [row for row in rows if (needle in row[selected].casefold() if selected is not None
                                           else any(needle in value.casefold() for value in row))]
        if order is not None:
            rows.sort(key=lambda row: _sort_value(row[order]), reverse=direction == 'desc')
        size = 20
        pages = max(1, -(-len(rows) // size))
        page = min(pages, page)
        return dict(merchant_id=mid, file=record, rows=rows[(page-1)*size:page*size],
                    page=page, pages=pages, count=len(rows))

    def upload(match, query, body, principal):
        mid = match[0]
        if not principal or not principal.explicit:
            raise PermissionError('explicit session required')
        require(principal, mid, 'investigate')
        try:
            return _file(api, mid, principal, body)
        except ValueError as exc:
            msg = str(exc)
            if not msg or not msg[0].isupper() or len(msg) > 190:
                msg = 'Không đọc được tệp. Kiểm tra định dạng.'
            return dict(merchant_id=mid, errors=[dict(message=msg)])

    upload.snapshot_read = handle.snapshot_read = True
    root = r'/api/merchants/([^/]+)/source-import/files'
    return [('GET', root, handle), ('POST', root, upload), ('GET', root + r'/([^/]+)', handle)]
