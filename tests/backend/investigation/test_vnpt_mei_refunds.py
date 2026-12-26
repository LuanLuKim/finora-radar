import pytest
from tests_vnpt_mei import CASE, TWO, allocation, row, world
from backend.investigation.mei import Memory, investigate


@pytest.mark.parametrize('refunds,verdict,review', [
    ([(250000, '')], 'DOUBLE_CHARGE', 250000),
    ([(250000, ''), (250000, '')], None, None),
    ([(250000, 'R1'), (250000, '')], None, None),
    ([(250000, 'R1'), (250000, 'R1')], 'DOUBLE_CHARGE', 250000),
    ([(250000, 'R1'), (250000, 'R2')], 'REVERSED', 0),
    ([(200000, ''), (300000, '')], 'REVERSED', 0),
    ([(250000, 'R1'), (240000, 'R1')], None, None),
    ([(800000, '')], None, None),
])
def test_refunds_for_one_payment(refunds, verdict, review):
    rows = [row('mei_reversals', str(i), txn_id='T2', amount_vnd=amount,
                status='completed', **({'refund_id': ref} if ref else {}))
            for i, (amount, ref) in enumerate(refunds)]
    index = world(*TWO, allocation('T1', 'I'), allocation('T2', 'I'), *rows)
    got = investigate(index, CASE, Memory())['result']
    assert (got['verdict'], got['review_refund_vnd']) == (verdict, review)
    if verdict:
        assert got['needs'] is None
    else:
        assert got['needs'] == 'reversal' and got['returned_vnd'] is got['net_vnd'] is None
        assert got['conflicting_ids'] == sorted(r.id for r in rows)
        assert [(m['source'], m['status'], m['why']) for m in got['missing']] == [
            ('REVERSALS', 'OK', 'đang mâu thuẫn, cần bên cung cấp xác nhận lại')]
        letter = dict(about='reversal', value='returned', txns=['T2'], letter='L1', at=CASE.opened_at)
        assert investigate(index, CASE, Memory(), findings={'reversal': letter})['result']['verdict'] is None
