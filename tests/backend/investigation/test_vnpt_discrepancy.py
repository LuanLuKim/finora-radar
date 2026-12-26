from dataclasses import replace
from itertools import permutations

import pytest

from backend.investigation.discrepancy import Event, settle

AT = '2026-12-25T10:00:00+07:00'
LATER = '2026-12-26T10:00:00+07:00'
FEE = Event('F', 'assert', 'FEE', 200000, 'CONTRACT', AT, AT, covers='fee')
REFUND = Event('R', 'assert', 'REFUND', 100000, 'REFUND_LEDGER', AT, AT, covers='refund')
DROP = Event('D', 'withdraw', '', 0, 'BANK', AT, AT, refers='R')
ADJUST = Event('A', 'assert', 'ADJUSTMENT', 150000, 'BANK', AT, AT, covers='correction')
EVENTS = [FEE, REFUND, DROP, replace(DROP, received_at=LATER), ADJUST]


def test_settlement_is_independent_of_delivery():
    results = [settle(350000, EVENTS[:i]) for i in range(2, 6)]
    assert [(r['explained_vnd'], r['unexplained_vnd']) for r in results] == [
        (300000, 50000), (200000, 150000), (200000, 150000), (350000, 0)]
    assert results[1] == results[2]
    assert results[3]['status'] == 'EXPLAINED' and results[3]['withdrawn'] == ['R']
    assert all(settle(350000, order) == results[3] for order in permutations(EVENTS))


def test_wait_for_missing_original_and_keep_disputes_open():
    waiting = settle(350000, [FEE, DROP])
    assert waiting['waiting_for'] == ['R'] and waiting['unexplained_vnd'] == 150000
    assert settle(350000, [DROP, FEE, REFUND])['unexplained_vnd'] == 150000
    for event in [replace(DROP, source='CUSTOMER'), replace(DROP, kind='dispute'),
                  replace(ADJUST, source='NOTE'), replace(DROP, source='CONTRACT')]:
        result = settle(350000, [FEE, REFUND, event])
        assert result['explained_vnd'] == 300000 and result['status'] == 'OPEN' and result['disputed']
        assert settle(300000, [FEE, REFUND, event])['status'] == 'OPEN'


def test_offsets_are_visible_and_negative_gaps_work():
    a = replace(FEE, amount_vnd=100)
    b = replace(a, event_id='B', amount_vnd=-100, covers='other')
    result = settle(0, [a, b])
    assert result['gross_vnd'] == 200 and result['unexplained_vnd'] == 0
    assert sorted(x['amount_vnd'] for x in result['by_cause']) == [-100, 100]
    assert settle(-100, [b])['status'] == 'EXPLAINED'
    assert settle(-99, [b])['status'] == 'CONFLICT'


@pytest.mark.parametrize('other,reason,amount', [
    (replace(FEE, amount_vnd=1), 'IDENTITY', 0),
    (replace(FEE, event_id='X'), 'SAME_MONEY_TWICE', 0),
    (replace(ADJUST, amount_vnd=150001), 'OVER_EXPLAINED', 350001),
])
def test_conflicts(other, reason, amount):
    got = settle(350000, [FEE, other])
    assert reason in got['conflicts'] and got['status'] == 'CONFLICT'
    assert got['explained_vnd'] == amount and got == settle(350000, [other, FEE])


@pytest.mark.parametrize('bad', [True, 1.0, 0, '100'])
def test_invalid_amount(bad):
    with pytest.raises(ValueError):
        settle(100, [replace(FEE, amount_vnd=bad)])
    if bad != 0:
        with pytest.raises(ValueError):
            settle(bad, [])


@pytest.mark.parametrize('change', [dict(at='2026-01-01'), dict(kind='bogus'), dict(cause='bogus'),
                                    dict(source='bogus'), dict(event_id=''), dict(refers='other')])
def test_invalid_fields(change):
    with pytest.raises(ValueError):
        settle(350000, [replace(FEE, **change)])
