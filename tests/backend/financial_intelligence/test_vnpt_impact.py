"""C1 to C6. The selective run must equal a full scan and count the rows it reads."""
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from tests_vnpt import AS_OF, CONFIG, MID, candidate, reference_rows, rule, slot, world

from backend.financial_intelligence.change_impact import RefRow, build_index, changed, decide, full_scan, run
from scripts.vnpt import oracle
from scripts.vnpt.population import order_id


def known():
    return [r for r in reference_rows() if r.available_at <= AS_OF]


def both(rows, old=None, new=None, late=None, **kw):
    before = build_index(rows)
    after = build_index(late) if late is not None else before
    out = run(before, after, old, new, verify=True, **kw)
    whole = full_scan(before, after, old, new)
    assert out['full_scan_equal'] and out['changed_ids'] == changed(whole)
    assert {k: v[1].as_dict() for k, v in whole.items() if k in out['touched_ids']} == out['after']
    return out


def test_c1_retroactive_rule_finds_orders_that_had_no_finding():
    out = both(known(), None, rule())
    want = {r['order_id'] for r in oracle.affected(world()) if r['merchant_id'] == MID}
    assert set(out['changed_ids']) == want and order_id(world(), slot(world(), 'q1/0')) in want
    assert order_id(world(), slot(world(), 'q3/0')) not in out['touched_ids']


def test_c1_the_notice_is_not_known_before_it_arrives():
    fourth = datetime.fromisoformat('2026-10-04T23:59:59+07:00')
    assert not rule().known_on(fourth) and rule().known_on(fourth + timedelta(days=1))
    index = build_index(reference_rows(), fourth)
    q1 = order_id(world(), slot(world(), 'q1/0'))
    assert decide(index, q1).status == 'UNPAIRED' and len(index.rows) < len(build_index(reference_rows(), AS_OF).rows)


def test_c2_narrower_dates_find_the_orders_left_out():
    out = both(reference_rows(), rule(), rule(effective_to='2026-10-31', version='v2'))
    assert out['changed_ids'] and all(out['after'][o]['status'] == 'UNPAIRED' for o in out['changed_ids'])
    days = {r.order_id: r.day for r in reference_rows() if r.side == 'internal'}
    assert min(days[o] for o in out['changed_ids']) > date(2026, 10, 31)


def test_c3_a_late_file_reopens_an_empty_lookup():
    rows = reference_rows()
    target = next(r for r in rows if r.side == 'partner' and r.code == '456')
    out = both([r for r in rows if r is not target], None, None, late=rows)
    assert len(out['changed_ids']) == 1 and out['before'][out['changed_ids'][0]]['status'] == 'UNPAIRED'


def test_c4_a_corrected_batch_checks_every_order_in_it():
    rows = reference_rows()
    w = world()
    pair = [order_id(w, slot(w, f'shared/{i}')) for i in range(2)]
    group = next(r.group_id for r in rows if r.order_id == pair[0])
    out = both(rows, changed_groups=[group])
    assert set(pair) <= set(out['touched_ids']) and out['changed_ids'] == []


def test_c5_the_same_event_twice_counts_once():
    rows = list(reference_rows())
    assert both(rows + rows[:20], None, rule()) == both(rows, None, rule())
    with pytest.raises(ValueError):
        build_index([rows[0], replace(rows[0], amount_vnd=1)])


def test_c6_another_rail_keeps_its_result():
    cards = {r.order_id for r in reference_rows() if r.side == 'internal' and r.rail == 'CARD'}
    assert cards and not cards & set(both(reference_rows(), None, rule())['touched_ids'])


def test_a_new_version_of_the_same_terms_changes_nothing():
    assert both(reference_rows(), rule(), rule(version='v2'))['changed_ids'] == []


def test_a_row_without_a_date_forces_a_full_run():
    rows = [*reference_rows(), RefRow('PSP-X', 'partner', None, 'P01', 'VIETQR', 'QR-1', 1, None)]
    out = both(rows, None, rule())
    assert out['fallback'] and len(out['touched_ids']) == out['orders_total']


def test_a_small_scope_reads_fewer_rows_than_a_full_scan():
    out = both(reference_rows(), None, rule(effective_to='2026-10-07'))
    assert out['changed_ids'] and out['rows_read'] < out['full_scan_rows_read']


@pytest.mark.parametrize('row', oracle.rule_mutations(CONFIG), ids=lambda r: r['mutant_id'])
def test_selection_misses_nothing_for_any_rule(row):
    both(reference_rows(), None, candidate(**row['candidate']))
