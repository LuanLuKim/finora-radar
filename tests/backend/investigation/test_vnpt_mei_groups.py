"""Complaints may share what they saw of a source, never what they concluded."""
from backend.investigation import mei, mei_groups as g

AT = '2026-11-18T10:00:00+07:00'
LATE, FRESH = [dict(period='2026-11', synced_to=AT)], [dict(period='2026-11', synced_to='2026-11-20T06:00:00+07:00')]
NOW = '2026-11-20T06:00:03+07:00'


def complaint(cid='C', partner='P04'):
    return mei.Complaint(cid, 'M1', 'A', 500_000, partner, (('T1', AT, None), ('T2', '2026-11-18T10:00:03+07:00', None)), '2026-11-19T06:00:03+07:00')


def seen(cid, states=LATE, partner='P04', as_of=NOW, source='LEDGER'):
    return dict(case_id=cid, partner_id=partner, as_of=as_of, states={source: states})


def names(others, own=(), as_of=NOW):
    return [k['source'] for k in g.known_bad(complaint(), as_of, others, own)]


def test_two_cases_are_needed_and_the_same_case_counts_once():
    assert names([seen('A')]) == [] == names([seen('A'), seen('A')])
    assert names([seen('A'), seen('B')]) == ['LEDGER']


def test_one_case_that_could_use_the_source_is_enough_to_read_it():
    assert names([seen('A'), seen('B'), seen('D', FRESH)]) == []


def test_other_partners_old_news_the_future_and_own_reads_do_not_count():
    assert names([seen('A', partner='P01'), seen('B', partner='P01')]) == []
    assert names([seen('A'), seen('B')], as_of='2026-11-20T10:00:04+07:00') == []
    assert names([seen('A'), seen('B')], as_of='2026-11-20T06:00:02+07:00') == []
    assert names([seen('A'), seen('B')], own=['LEDGER']) == []
    assert names([seen('C'), seen('A')]) == []                                            # a case is not a witness for itself


def test_the_allocation_is_compared_by_month_not_by_time():
    october = [dict(period='2026-10', synced_to='2026-11-20T06:00:00+07:00')]
    assert names([seen('A', october, source='ALLOCATION'), seen('B', october, source='ALLOCATION')]) == ['ALLOCATION']
    assert names([seen('A', FRESH, source='ALLOCATION'), seen('B', october, source='ALLOCATION')]) == []


def case(cid, ref, entries, partner='P05', at=AT):
    return dict(case_id=cid, partner_id=partner, channel='VI', notices=[('N', at, ref)], entries=entries)


def test_a_prefix_needs_three_cases_of_one_partner():
    rows = [case(c, f'VQ-TX-{c}', [f'TX-{c}']) for c in 'ABC']
    assert g.patterns(rows[:2]) == [] == g.patterns([*rows[:2], case('D', 'VQ-TX-D', ['TX-D'], partner='P01')])
    [found] = g.patterns(rows)
    assert (found['prefix'], found['cases'], found['first_seen']) == ('VQ-', ['A', 'B', 'C'], '2026-11-18')


def test_a_reference_that_fits_two_entries_or_none_is_no_pattern():
    assert g.patterns([case(c, f'VQ-TX-{c}', [f'TX-{c}', c]) for c in 'ABC']) == []
    assert g.patterns([case(c, 'KHAC', [f'TX-{c}']) for c in 'ABC']) == []
