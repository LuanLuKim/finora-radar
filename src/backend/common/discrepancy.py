"""Shared contract for immutable discrepancy evidence."""
from dataclasses import dataclass, field
from datetime import datetime

CAUSES: dict[str, str] = {
    'FEE': 'Phí theo hợp đồng', 'REFUND': 'Khoản hoàn đã trừ', 'NOT_DUE': 'Chưa tới hạn trả',
    'PARTNER_OWES': 'Đối tác còn phải trả', 'COD_NOT_REMITTED': 'Tiền thu hộ chưa chuyển',
    'VOUCHER': 'Voucher, chiết khấu', 'ADJUSTMENT': 'Điều chỉnh khác', 'MISSING_ENTRY': 'Thiếu bút toán',
}

# AUTHORITY dùng tạm, chưa có kế toán xác nhận.
AUTHORITY: dict[str, frozenset[str]] = {
    'FEE': frozenset(('CONTRACT', 'PARTNER_STATEMENT', 'ENGINE')),
    'REFUND': frozenset(('REFUND_LEDGER', 'PARTNER_STATEMENT', 'BANK', 'ENGINE')),
    'NOT_DUE': frozenset(('PARTNER_STATEMENT', 'ENGINE')),
    'PARTNER_OWES': frozenset(('PARTNER_STATEMENT', 'ENGINE')),
    'COD_NOT_REMITTED': frozenset(('PARTNER_STATEMENT', 'ENGINE')),
    'VOUCHER': frozenset(('PARTNER_STATEMENT', 'CONTRACT')),
    'ADJUSTMENT': frozenset(('PARTNER_STATEMENT', 'BANK', 'REFUND_LEDGER')),
    'MISSING_ENTRY': frozenset(('BOOKS', 'ENGINE')),
}
SOURCES = frozenset(('CUSTOMER', 'NOTE')).union(*AUTHORITY.values())


def money_key(cause, order, line_id, reference, line_type, at):
    """Document times are already normalized to Vietnam time by the reader."""
    if reference:
        return cause, order, line_type, reference, at[:10]
    return cause, line_id


@dataclass(frozen=True)
class Event:
    event_id: str
    kind: str
    cause: str
    amount_vnd: int
    source: str
    at: str
    received_at: str = field(compare=False)
    refers: str = ''
    covers: str = ''
    doc_id: str = ''
    order_id: str = ''
    evidence_ids: tuple[str, ...] = ()
    reference: str = ''
    line_type: str = ''

    def __post_init__(self):
        object.__setattr__(self, 'evidence_ids', tuple(self.evidence_ids))
        for key in ('event_id', 'kind', 'cause', 'source', 'refers', 'covers', 'doc_id', 'order_id',
                    'reference', 'line_type'):
            value = getattr(self, key)
            if not isinstance(value, str) or value.strip() != value or (value and not value.isprintable()):
                raise ValueError(f'{key} không hợp lệ.')
        if not self.event_id or self.source not in SOURCES:
            raise ValueError('Thiếu event_id hoặc source không hợp lệ.')
        for key in ('at', 'received_at'):
            try:
                if datetime.fromisoformat(getattr(self, key)).tzinfo is None:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValueError(f'{key} phải có ngày giờ ISO và múi giờ.') from None
        if type(self.amount_vnd) is not int:
            raise ValueError('amount_vnd phải là số nguyên.')
        if self.kind == 'assert':
            if self.cause not in CAUSES or not self.amount_vnd or self.refers:
                raise ValueError('Cần nguyên nhân hợp lệ, số tiền khác 0 và không có refers.')
        elif self.kind == 'credit':
            if (self.source != 'BANK' or not self.doc_id or not self.covers or self.amount_vnd <= 0
                    or self.cause or self.order_id or self.refers or self.reference):
                raise ValueError('Khoản trả bù cần sao kê và mã giao dịch ngân hàng.')
        elif self.kind in ('dispute', 'withdraw'):
            letter = self.kind == 'dispute' and self.doc_id and self.source in ('CUSTOMER', 'NOTE')
            if self.cause or self.amount_vnd or not (self.refers or letter) or self.covers:
                raise ValueError('Tin rút hoặc phản bác chỉ được trỏ tới chứng từ gốc, số tiền bằng 0.')
        else:
            raise ValueError('kind không hợp lệ.')
