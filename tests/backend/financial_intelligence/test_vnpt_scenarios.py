"""H7. Two sets of terms over the same past transactions. Expected figures are worked out by hand."""
from datetime import date, datetime, timedelta, timezone

import pytest

from backend.financial_intelligence.scenarios import Sale, Terms, change_terms, compare

VN = timezone(timedelta(hours=7))
AS_OF = date(2026, 11, 13)
HOLIDAYS = frozenset({date(2026, 9, 2)})


def sale(oid='O1', amount=1_000_000, partner='P1', day=2, hour=10, received=0, rail='CARD', mid='M1'):
    return Sale(oid, mid, partner, rail, amount, datetime(2026, 11, day, hour, tzinfo=VN), received)


def terms(bps=100, days=1, partner='P1', key=None, **extra):
    return Terms(key or f'{partner}-{bps}-{days}', partner, 'CARD', date(2026, 1, 1), None, bps, days, 17, **extra)


def run(sales, base, trial, **options):
    return compare(sales, base, trial, as_of=AS_OF, holidays=options.pop('holidays', HOLIDAYS), release_id='REL-1', **options)


def test_ten_billion_from_100_to_120_bps():
    sales = [sale(f'O{i}', 100_000_000, received=99_000_000) for i in range(100)]
    out = run(sales, [terms(100)], [terms(120)])
    assert (out['baseline']['fee_vnd'], out['scenario']['fee_vnd']) == (100_000_000, 120_000_000)
    assert out['delta']['net_vnd'] == -20_000_000 and out['changed_orders'] == 100
    assert out['bank_recorded_vnd'] == 9_900_000_000 and out['mode'] == 'SIMULATION'


def test_a_slower_payout_moves_dates_and_ages_but_not_money():
    out = run([sale(day=11), sale('O2', day=12)], [terms(days=1)], [terms(days=3)])      # Wed and Thu
    assert out['delta']['fee_vnd'] == out['delta']['net_vnd'] == 0
    assert out['baseline']['schedule'] == {'2026-11-12': 990_000, '2026-11-13': 990_000}
    assert out['scenario']['schedule'] == {'2026-11-16': 990_000, '2026-11-17': 990_000}
    assert out['baseline']['due_vnd'] == 1_980_000 and out['scenario']['not_due_vnd'] == 1_980_000
    assert out['delta']['waiting_vnd_days'] == 990_000 * (4 + 4)


def test_only_the_partner_in_scope_changes():
    out = run([sale(), sale('O2', partner='P2', mid='M2')], [terms(), terms(partner='P2')], [terms(150), terms(partner='P2')])
    assert out['changed_orders'] == 1 and {(r['merchant_id'], r['partner_id']): r['fee_delta_vnd'] for r in out['groups']} == {
        ('M1', 'P1'): 5_000, ('M2', 'P2'): 0}


def test_an_unknown_calendar_is_reported_and_no_date_is_chosen():
    out = run([sale()], [terms()], [terms(120)], holidays=None)
    assert out['status'] == 'INSUFFICIENT' and out['problems'] == [dict(code='CALENDAR_MISSING', order_ids=['O1'])]
    assert out['delta'] is None and out['scenario'] is None


def test_conflicting_or_absent_terms_are_reported():
    out = run([sale()], [terms()], [terms(120), terms(130)])
    assert out['problems'] == [dict(code='TERMS_CONFLICT', order_ids=['O1'])] and out['delta'] is None
    assert run([sale()], [terms()], [])['problems'][0]['code'] == 'TERMS_MISSING'


def test_the_same_terms_give_no_difference_and_the_same_id():
    first, second = (run([sale(), sale('O2', day=6, hour=20)], [terms()], [terms()]) for _ in range(2))
    assert first == second and first['changed_orders'] == 0 and set(first['delta'].values()) == {0}


def test_terms_apply_by_transaction_day():
    old = Terms('A', 'P1', 'CARD', date(2026, 1, 1), date(2026, 11, 4), 100, 1, 17)
    new = Terms('B', 'P1', 'CARD', date(2026, 11, 5), None, 200, 1, 17)
    out = run([sale(day=4), sale('O2', day=5)], [terms()], [old, new])
    assert out['delta']['fee_vnd'] == 10_000 and out['changed_ids'] == ['O2']


def test_a_policy_diff_names_what_changed():
    assert run([sale()], [terms(key='K')], [terms(120, key='K')])['policy_diff'] == [
        dict(policy_id='K', field='percent_bps', before=100, after=120)]


@pytest.mark.parametrize('bad', [dict(bps=-1), dict(bps=10_001), dict(days=-1), dict(days=61), dict(bps=1.5)])
def test_impossible_terms_are_refused(bad):
    with pytest.raises(ValueError):
        terms(**bad)


def test_a_change_from_a_day_splits_the_running_terms():
    trial = change_terms([terms(100, key='K'), terms(100, partner='P2')], 'P1', 'CARD', date(2026, 11, 5), percent_bps=200)
    assert [(t.policy_id, t.effective_to, t.percent_bps) for t in trial] == [
        ('K', date(2026, 11, 4), 100), ('K+thử', None, 200), ('P2-100-1', None, 100)]
    assert run([sale(day=4), sale('O2', day=5)], [terms(100, key='K')], trial)['changed_ids'] == ['O2']


def test_a_change_that_matches_no_terms_is_refused():
    with pytest.raises(ValueError):
        change_terms([terms()], 'P9', 'CARD', date(2026, 11, 5), percent_bps=200)
