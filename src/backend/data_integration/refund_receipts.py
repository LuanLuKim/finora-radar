"""Supplement one merchant's refunds without replacing an attested source export."""
from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from backend.common.canonical import sha256_hex

from .merchant_files import RefundIndex
from .models import NormalizedDataSnapshot, Record, SourceArtifact, SourceRef
from .snapshot import seal

MAX_BYTES = 48 * 1024
MAPPING = 'refund-receipts-vn/1'
_VN = timezone(timedelta(hours=7))
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}')
_COLUMNS = {
    'mã cửa hàng': 'merchant_id', 'mã đơn': 'order_id', 'mã thanh toán': 'payment_id',
    'mã hoàn': 'refund_id', 'số tiền': 'amount_vnd', 'trạng thái': 'status', 'thời điểm': 'occurred_at',
}
_STATUSES = {'đã hoàn': 'completed', 'đang chờ': 'pending', 'thất bại': 'failed'}


def _label(value: str) -> str:
    return unicodedata.normalize('NFC', value.strip()).casefold()


def _instant(value: str) -> datetime:
    """The local CSV contract explicitly uses Vietnam time unless ISO supplies an offset."""
    try:
        if re.fullmatch(r'[0-9]{2}/[0-9]{2}/[0-9]{4} [0-9]{2}:[0-9]{2}(:[0-9]{2})?', value):
            stamp = datetime.strptime(value, '%d/%m/%Y %H:%M:%S' if value.count(':') == 2 else '%d/%m/%Y %H:%M')
        elif re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(:[0-9]{2})?(Z|[+-][0-9]{2}:[0-9]{2})?', value):
            stamp = datetime.fromisoformat(value)
        else:
            raise ValueError
        return stamp.astimezone(_VN) if stamp.tzinfo else stamp.replace(tzinfo=_VN)
    except (ValueError, OverflowError) as exc:
        raise ValueError('Dùng ngày giờ hợp lệ theo mẫu 15/09/2026 14:30 hoặc ISO 8601.') from exc


def _amount(value: str) -> int:
    if not re.fullmatch(r'([0-9]{1,15}|[1-9][0-9]{0,2}(\.[0-9]{3}){1,4})( ?(đ|₫|VND))?', value, re.I):
        raise ValueError('Số tiền phải là đồng nguyên dương, ví dụ 300.000 hoặc 300000.')
    amount = int(re.sub('[^0-9]', '', value))
    if amount < 1:
        raise ValueError('Số tiền phải lớn hơn 0 đồng.')
    return amount


def _error(line: int, message: str) -> dict:
    return dict(line=line, action='error', message=message, order_id='', payment_id='',
                refund_id='', amount_vnd=None, status='')


def _parse(text: str, merchant_id: str) -> list[dict]:
    text = text.removeprefix('\ufeff')
    delimiter = ';' if ';' in text.partition('\n')[0] else ','
    reader = csv.reader(io.StringIO(text, newline=''), delimiter=delimiter, strict=True)
    rows = []
    try:
        headers = [_label(value) for value in next(reader, [])]
        names = [_COLUMNS.get(name, name) for name in headers]
        if len(names) != len(_COLUMNS) or set(names) != set(_COLUMNS.values()):
            return [_error(1, 'Sai tiêu đề. Dùng đúng bảy cột của tệp mẫu, không thêm dữ liệu khách hàng.')]
        for values in reader:
            if not values:
                continue
            row = _error(reader.line_num, 'Số cột không khớp tiêu đề.')
            rows.append(row)
            if len(values) != len(names):
                continue
            fields = dict(zip(names, (value.strip() for value in values)))
            try:
                if fields['merchant_id'] != merchant_id:
                    raise ValueError('Mã cửa hàng khác cửa hàng đang mở.')
                for field in ('order_id', 'refund_id'):
                    if not _ID.fullmatch(fields[field]):
                        raise ValueError('Kiểm tra mã đơn, mã thanh toán và mã hoàn. Không dùng công thức Excel.')
                    row[field] = fields[field]
                row['amount_vnd'] = _amount(fields['amount_vnd'])
                if not _ID.fullmatch(fields['payment_id']):
                    row['unlinked'] = True
                    raise ValueError('Mã hoàn chưa gắn với lần thu gốc. Kiểm tra cột Mã thanh toán trên biên nhận.')
                row['payment_id'] = fields['payment_id']
                status = _label(fields['status'])
                status = _STATUSES.get(status, status)
                if status not in _STATUSES.values():
                    raise ValueError('Chọn trạng thái Đã hoàn, Đang chờ hoặc Thất bại.')
                row.update(status=status, occurred_at=_instant(fields['occurred_at']).isoformat(),
                           action='add', message='Biên nhận mới.')
            except ValueError as exc:
                row['message'] = str(exc)
    except csv.Error:
        rows.append(_error(reader.line_num or 1, 'CSV không hợp lệ. Kiểm tra dấu phân cách và dấu ngoặc kép.'))
    return rows or [_error(1, 'Tệp chưa có dòng biên nhận.')]


def _revision(row: dict, old: Record | None, payment: Record | None, cutoff: datetime,
              artifact: SourceArtifact, mid: str, key: str) -> Record | None:
    at = datetime.fromisoformat(row['occurred_at'])
    status, rid = row['status'], row['refund_id']
    if payment is None or payment.get('order_id') != row['order_id']:
        row['unlinked'] = True
        raise ValueError('Mã hoàn chưa gắn với lần thu gốc. Mã thanh toán không thuộc đơn tại cửa hàng đang mở.')
    captured = payment.get('completed_at') or payment.get('initiated_at')
    if captured is None or at < captured or at > cutoff:
        raise ValueError('Thời điểm phải từ lúc thu tiền đến hết mốc đối soát hiện tại.')
    if old:
        if (old.get('payment_id') != row['payment_id'] or old.get('order_id') not in (None, row['order_id'])
                or old.get('amount_vnd') != row['amount_vnd']):
            raise ValueError('Mã hoàn đã có nhưng khác đơn, giao dịch hoặc số tiền.')
        previous = old.get('status')
        same_time = (old.get('completed_at') if status == 'completed' else old.get('requested_at')
                     if status == 'pending' else old.get('failed_at'))
        if (previous == status or status == 'pending') and same_time in (at, at.isoformat()):
            row.update(action='duplicate', message='Đã ghi nhận. Không tính thêm tiền.')
            return None
        if previous != 'pending' or status == 'pending' or not old.get('requested_at') or at < old.get('requested_at'):
            raise ValueError('Chỉ cập nhật yêu cầu đang chờ với kết quả từ thời điểm yêu cầu trở đi.')
        row.update(action='update', message='Cập nhật yêu cầu đang chờ.', replaces=old.ref.artifact_sha256)

    fields = dict(old.fields if old else {}, merchant_id=mid, order_id=row['order_id'],
                  payment_id=row['payment_id'], refund_id=key, provider_refund_id=rid,
                  amount_vnd=row['amount_vnd'], status=status,
                  requested_at=old.get('requested_at') if old else at if status == 'pending' else None,
                  completed_at=at if status == 'completed' else None)
    if status == 'failed':
        fields['failed_at'] = at.isoformat()
    ref = SourceRef('refund_receipts', 'refunds', key, mid, artifact.sha256, f"line:{row['line']}", MAPPING)
    return Record('refunds', key, mid, fields, ref, revision=old.revision + 1 if old else 1)


def supplement(snapshot: NormalizedDataSnapshot, text: str, cutoff: datetime, received_at: datetime,
               base_version: int) -> tuple[list[dict], NormalizedDataSnapshot | None]:
    """Build a candidate only. No writes, no extension of the covered business window."""
    mid = snapshot.merchant_id
    sha = sha256_hex(text)
    data = text.encode('utf-8')
    artifact = SourceArtifact(f'receipts/{sha}.csv', sha, hashlib.md5(data, usedforsecurity=False).hexdigest(),
                              len(data), f'RCPT-{sha}', received_at)
    rows = _parse(text, mid)
    refunds = {r.key: r for r in snapshot.records('refunds') if r.merchant_id == mid}
    index = RefundIndex(mid, snapshot.records('payments'), refunds.values())
    staged = {}
    for row in rows:
        if row['action'] == 'error':
            continue
        rid = row['refund_id']
        try:
            row['payment_id'] = index.aliases.get(row['payment_id'], row['payment_id'])
            linked = index.payments.get(row['payment_id'])
            if not linked or linked.get('order_id') != row['order_id']:
                row['unlinked'] = True
            payment, previous = index.resolve(dict(row, provider_refund_id=rid))
            identity = (payment.get('provider_code'), rid)
            if identity in staged:
                if any(staged[identity][field] != row[field] for field in
                       ('payment_id', 'order_id', 'amount_vnd', 'status', 'occurred_at')):
                    raise ValueError('Một mã hoàn có nội dung khác nhau trong cùng tệp.')
                row.update(action='duplicate', message='Dòng lặp trong cùng tệp. Chỉ tính một lần.')
                continue
            staged[identity] = row
            key = previous.key if previous else rid
            if not previous and key in refunds:
                if refunds[key].get('provider_refund_id') != rid:
                    raise ValueError('Mã hoàn trùng mã nội bộ. Cần đối chiếu lại với đối tác.')
                # Internal IDs must remain unique even when two providers use the same reference.
                key = 'RF-' + sha256_hex(repr(identity))
                if key in refunds:
                    raise ValueError('Mã hoàn trùng mã nội bộ.')
            record = _revision(row, previous, payment, cutoff, artifact, mid, key)
            if record:
                refunds[record.key] = record
        except ValueError as exc:
            row.update(action='error', message=str(exc))
    if any(row['action'] == 'error' for row in rows) or all(row['action'] == 'duplicate' for row in rows):
        return rows, None

    coverage = dict(snapshot.coverage)
    if cov := coverage.get('refunds'):
        days = [at.date() for item in refunds.values() if (at := item.get('requested_at'))]
        coverage['refunds'] = replace(cov, rows_seen=cov.rows_seen + len(rows),
            rows_accepted=cov.rows_accepted + sum(row['action'] in ('add', 'update') for row in rows),
            rows_duplicate=cov.rows_duplicate + sum(row['action'] == 'duplicate' for row in rows),
            observed_min=min(days, default=None), observed_max=max(days, default=None),
            reasons=tuple(reason for reason in cov.reasons if reason != 'ATTESTED_EMPTY'))
    collections = dict(snapshot.collections, refunds=tuple(sorted(refunds.values(), key=lambda r: r.key)))
    return rows, seal(replace(snapshot, collections=collections, coverage=coverage, base_version=base_version,
                              snapshot_version=base_version + 1, artifacts=(*snapshot.artifacts, artifact)))
