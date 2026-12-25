"""Excel turns times and months into real dates. They read the same as the CSV."""
from base64 import b64encode
from datetime import datetime
from io import BytesIO

import pytest
from openpyxl import Workbook

from backend.data_integration.complaint_sources import read


def book(*rows):
    out, file = Workbook(), BytesIO()
    for row in rows:
        out.active.append(row)
    out.save(file)
    return b64encode(file.getvalue()).decode()


def test_excel_dates_are_read_as_vietnam_time():
    rows = read('LEDGER', book(['Mã giao dịch', 'Tài khoản', 'Số tiền', 'Thời điểm', 'Trạng thái'], ['A1', 'ACC-1', 750000, datetime(2026, 12, 10, 8, 0, 4), 'Hoàn tất']))
    assert rows == [dict(txn_id='A1', account='ACC-1', amount_vnd=750_000, at='2026-12-10T08:00:04+07:00', status='completed')]
    assert read('ALLOCATION', book(['Mã giao dịch', 'Mã hóa đơn', 'Kỳ'], ['A1', 'HD1', datetime(2026, 12, 1)]))[0]['period'] == '2026-12'


def test_the_status_of_a_refund_is_read_and_may_be_left_out():
    of = lambda text: [r.get('status') for r in read('REVERSALS', b64encode(text.encode()).decode())]
    assert of('Mã giao dịch,Số tiền,Trạng thái\nT1,500000,Thất bại\nT2,500000,Hoàn tất\n') == ['failed', 'completed']
    assert of('Mã giao dịch,Số tiền\nT1,500000\n') == [None]
    with pytest.raises(ValueError, match='Trạng thái'):
        of('Mã giao dịch,Số tiền,Trạng thái\nT1,500000,\n')
