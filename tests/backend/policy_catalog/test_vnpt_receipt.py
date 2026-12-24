"""Receipt text becomes draft fields. A doubtful field stays empty."""
import pytest

from backend.policy_intake.receipt_draft import parse_receipt


@pytest.mark.parametrize('text, want', [
    ('Số tiền: 500.000 đ\nThời gian: 10:00:03 18/11/2026\nMã giao dịch: TX-1', (500_000, '2026-11-18T10:00:03+07:00', 'TX-1')),
    ('So tien 1,250,000 VND\nNgày 18-11-2026 lúc 09:05\nMã tham chiếu FT263_9', (1_250_000, '2026-11-18T09:05:00+07:00', 'FT263_9')),
    ('Số tiền: 500.000 đ\nSố tiền: 700.000 đ\nNgày 31/02/2026 10:00', (None, None, None)),
    ('Số dư: 9.000.000 đ', (None, None, None))])
def test_fields(text, want):
    out = parse_receipt(text)
    assert (out['amount_vnd'], out['at'], out['txn_ref']) == want
