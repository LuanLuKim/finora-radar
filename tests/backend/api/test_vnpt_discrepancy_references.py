"""One payment can have different row identifiers in two documents."""
from base64 import b64encode

import pytest

from backend.data_integration.discrepancy_documents import to_events
from backend.investigation.discrepancy import settle

AT = '2026-12-25T00:30:00+07:00'
HEADER = 'Mã đơn,Mã dòng,Loại khoản,Số tiền,Trạng thái,Thời điểm'


def statement(key, line, ref, *, at=AT, order='A', kind='refund', amount=100, previous=None):
    header = HEADER
    row = f'{order},{line},{kind},-{amount},Hoàn tất,{at}'
    if ref is not None:
        header += ',Mã tham chiếu'
        row += ',' + ref
    data = b64encode(f'{header}\n{row}\n'.encode()).decode()
    doc = dict(doc_type='REFUND_LEDGER' if key == 'ledger' else 'PARTNER_STATEMENT',
               doc_key=key, issued_at=AT, data=data)
    events, leads = to_events(doc, ['A', 'B'], previous)
    assert not leads
    return doc, events


def test_reference_across_two_ledgers_matches_by_vietnam_day_and_retains_both_lines():
    _, first = statement('partner', 'P1', 'RF1')
    _, second = statement('ledger', 'L9', 'RF1', at='2026-12-24T18:00:00Z')
    result = settle(100, first + second)
    assert result['status'] == 'EXPLAINED' and len(result['active']) == 2
    assert {e.covers for e in first + second} == {'P1', 'L9'}


@pytest.mark.parametrize('change', [
    dict(at='2026-12-26T00:30:00+07:00'), dict(kind='commission'), dict(order='B'), dict(ref='TX2')
], ids=['different-day', 'different-fee', 'different-order', 'different-reference'])
def test_shared_line_and_amount_are_not_enough_to_merge(change):
    fields = dict(ref='TX1', kind='payment_fee')
    _, first = statement('one', 'SAME', **fields)
    _, second = statement('two', 'SAME', **(fields | change))
    result = settle(200, first + second)
    assert result['status'] == 'EXPLAINED' and len(result['by_cause']) == 2


def test_same_reference_different_amount_conflicts():
    _, first = statement('partner', 'P1', 'RF1')
    _, second = statement('ledger', 'L9', 'RF1', amount=150)
    result = settle(250, first + second)
    assert result['status'] == 'CONFLICT' and result['explained_vnd'] == 0


def test_revised_reference_with_unchanged_line_withdraws_only_old_claim():
    old, first = statement('partner', 'P1', 'RF1')
    _, second = statement('ledger', 'L9', 'RF1')
    _, revision = statement('partner', 'P1', 'RF2', previous=old)
    result = settle(200, first + second + revision)
    assert result['withdrawn'] == [first[0].event_id] and result['status'] == 'EXPLAINED'


def test_without_reference_use_line_id_even_if_column_is_absent():
    _, first = statement('partner', 'P1', None)
    _, second = statement('ledger', 'P1', '')
    _, third = statement('other', 'P2', None)
    assert settle(200, first + second + third)['status'] == 'EXPLAINED'


def test_cancelled_reference_does_not_cancel_a_different_payment_on_same_line():
    old, first = statement('partner', 'P1', 'RF1')
    data = (f'{HEADER},Mã tham chiếu\nA,P1,refund,-100,Hủy,{AT},RF1\n'
            f'A,P1,refund,-100,Hoàn tất,{AT},RF2\n')
    events, leads = to_events(dict(old, data=b64encode(data.encode()).decode()), ['A'], old)
    result = settle(100, first + events)
    assert not leads and result['withdrawn'] == [first[0].event_id] and result['status'] == 'EXPLAINED'
