"""M1. The same complaint must end differently when only the evidence differs, and stay open when it is not enough."""
import pytest
from tests_vnpt_mei import CASE, NOW, OPENED, STATES, T1, T2, TWO, allocation, build, entry, invoice, row, state, world

from backend.investigation.mei import Memory, investigate


def run(*rows, states=None, **options):
    return investigate(world(*rows, states=states), CASE, Memory(), **options)


def without(name):
    return [s for s in STATES if not s.key.startswith(name)]


def test_two_notices_of_one_entry_are_one_charge():
    out = run(entry('T1', T1))
    assert out['result']['verdict'] == 'NOTICE_REPEATED' and out['stop_reason'] == 'ENOUGH_EVIDENCE'
    assert out['result']['charged_times'] == 1 and out['result']['review_refund_vnd'] == 0
    assert [s['source'] for s in out['steps']] == ['LEDGER']               # nothing else is asked for


def test_two_entries_on_one_invoice_are_a_double_charge():
    out = run(*TWO, allocation('T1', 'I1'), allocation('T2', 'I1'))
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and out['result']['review_refund_vnd'] == 500_000
    assert {'mei_allocation:AL-T1', 'mei_allocation:AL-T2'} <= set(out['result']['decisive_ids'])


def test_two_entries_on_two_invoices_are_two_duties():
    out = run(*TWO, allocation('T1', 'I1'), allocation('T2', 'I2'))
    assert out['result']['verdict'] == 'TWO_OBLIGATIONS' and out['result']['review_refund_vnd'] == 0
    assert out['result']['charged_times'] == 2 and out['result']['could_change']


def test_a_reversed_entry_leaves_one_charge_and_needs_no_allocation():
    out = run(*TWO, row('mei_reversals', 'R1', txn_id='T2', amount_vnd=500_000))
    assert out['result']['verdict'] == 'REVERSED' and out['result']['net_vnd'] == 500_000
    assert 'ALLOCATION' not in [s['source'] for s in out['steps']]


def test_a_partial_refund_lowers_the_amount_to_review():
    out = run(*TWO, row('mei_reversals', 'R1', txn_id='T2', amount_vnd=200_000), allocation('T1', 'I1'), allocation('T2', 'I1'))
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and out['result']['review_refund_vnd'] == 300_000


def test_an_allocation_of_the_wrong_period_is_not_used():
    old = [s for s in without('ALLOCATION') if not s.key.startswith('INVOICES')] + [state('ALLOCATION', period='2026-10')]
    out = run(*TWO, allocation('T1', 'I1'), allocation('T2', 'I1'), states=old)
    assert out['result']['verdict'] is None and out['stop_reason'] == 'NO_SOURCE_LEFT'
    need = out['result']['missing'][0]
    assert need['source'] == 'ALLOCATION' and '11/2026' in need['ask'] and need['provider']


def test_an_older_table_does_not_hide_the_current_one():
    both = [*STATES, state('ALLOCATION', period='2026-10')]
    assert run(*TWO, allocation('T1', 'I1'), allocation('T2', 'I1'), states=both)['result']['verdict'] == 'DOUBLE_CHARGE'


def test_a_ledger_that_has_not_caught_up_cannot_prove_one_charge():
    late = without('LEDGER') + [state('LEDGER', synced=T1)]
    out = run(entry('T1', T1), row('mei_bank', 'B1', account='ACC-1', txn_id='T1', amount_vnd=500_000, at=T1),
              row('mei_bank', 'B2', account='ACC-1', txn_id='T2', amount_vnd=500_000, at=T2),
              allocation('T1', 'I1'), allocation('T2', 'I1'), states=late)
    assert out['steps'][0]['status'] == 'LAGGING' and out['result']['verdict'] == 'DOUBLE_CHARGE'


def test_a_pending_entry_is_not_a_completed_charge():
    out = run(entry('T1', T1), entry('T2', T2, status='pending'), states=without('BANK'))
    assert out['result']['verdict'] is None


def test_two_invoice_numbers_for_one_duty_are_still_a_double_charge():
    out = run(*TWO, allocation('T1', 'I1'), allocation('T2', 'I2'), invoice('T1', 'I1', 'D'), invoice('T2', 'I2', 'D'), cross_check=True)
    assert out['result']['verdict'] == 'DOUBLE_CHARGE'


def test_sources_that_contradict_each_other_keep_the_case_open():
    out = run(*TWO, allocation('T1', 'I1'), allocation('T2', 'I2'), invoice('T1', 'I1'), invoice('T2', 'I1'), cross_check=True)
    assert out['result']['verdict'] is None and out['stop_reason'] == 'CONFLICT' and out['result']['conflicting_ids']


def test_a_notice_that_names_another_entry_blocks_one_charge():
    from dataclasses import replace
    case = replace(CASE, notices=(('N1', T1, 'T1'), ('N2', T2, 'T9')))
    assert investigate(world(entry('T1', T1)), case, Memory())['result']['verdict'] is None


def test_another_purchase_or_another_shop_is_not_counted():
    other = [entry('T7', '2026-11-18T15:00:00+07:00'), row('mei_ledger', 'T8', mid='M2', account='ACC-1', txn_id='T8',
             amount_vnd=500_000, at=T2, status='completed')]
    assert run(entry('T1', T1), *other)['result']['charged_times'] == 1


def test_a_restricted_source_is_not_read_and_not_named():
    out = run(*TWO, allocation('T1', 'I1', permitted=False), allocation('T2', 'I1', permitted=False), states=without('INVOICES'))
    assert out['result']['verdict'] is None and 'AL-T1' not in str(out)


def test_the_budget_is_respected_and_reported():
    out = run(*TWO, allocation('T1', 'I1'), allocation('T2', 'I1'), budget=3)
    assert out['cost'] <= 3 and out['stop_reason'] == 'BUDGET_EXHAUSTED' and out['result']['verdict'] is None


def test_every_step_says_why_and_what_is_left():
    out = run(*TWO, allocation('T1', 'I1'), allocation('T2', 'I2'))
    assert all(s['why'] and s['cost'] > 0 for s in out['steps'])
    assert len(out['steps'][-1]['open_after']) == 1 and {r['hypothesis'] for r in out['result']['rejected']} == {
        'NOTICE_REPEATED', 'REVERSED', 'DOUBLE_CHARGE'}
    assert all(r['because'] for r in out['result']['rejected'])


def test_evidence_that_comes_later_is_invisible_before_it_exists():
    later = '2026-11-25T09:00:00+07:00'
    rows = [*[s for s in STATES if s.key[:5] not in ('ALLOC', 'INVOI')], *TWO, state('ALLOCATION', at=later),
            *[r.__class__(r.merchant_id, r.kind, r.key, r.fields, r.source_id, later) for r in (allocation('T1', 'I1'), allocation('T2', 'I1'))]]
    assert investigate(build(rows, NOW), CASE, Memory())['result']['verdict'] is None
    assert investigate(build(rows, '2026-11-26T09:00:00+07:00'), CASE, Memory())['result']['verdict'] == 'DOUBLE_CHARGE'
    assert OPENED < NOW


def test_the_memory_moves_a_source_that_keeps_failing_behind_its_substitute():
    memory = Memory()
    for _ in range(30):
        memory.learn(CASE, 'ALLOCATION', False)
        memory.learn(CASE, 'INVOICES', True)
    rows = (*TWO, allocation('T1', 'I1'), allocation('T2', 'I1'), invoice('T1', 'I1'), invoice('T2', 'I1'))
    first, taught = run(*rows), investigate(world(*rows), CASE, memory)
    assert 'ALLOCATION' in [s['source'] for s in first['steps']]
    assert [s['source'] for s in taught['steps']] == ['LEDGER', 'REVERSALS', 'INVOICES']
    assert first['result']['verdict'] == taught['result']['verdict']


@pytest.mark.parametrize('order', [('BANK', 'INVOICES', 'REVERSALS', 'ALLOCATION', 'LEDGER'), ('LEDGER', 'ALLOCATION', 'REVERSALS', 'INVOICES', 'BANK')])
def test_the_reading_order_changes_the_cost_not_the_answer(order):
    rows = (*TWO, allocation('T1', 'I1'), allocation('T2', 'I2'), invoice('T1', 'I1'), invoice('T2', 'I2'),
            row('mei_bank', 'B1', account='ACC-1', txn_id='T1', amount_vnd=500_000, at=T1),
            row('mei_bank', 'B2', account='ACC-1', txn_id='T2', amount_vnd=500_000, at=T2))
    assert run(*rows, order=order)['result']['verdict'] == run(*rows)['result']['verdict'] == 'TWO_OBLIGATIONS'


def test_a_second_source_that_cannot_be_used_does_not_block_the_answer():
    out = run(*TWO, allocation('T1', 'I1'), allocation('T2', 'I1'), states=without('INVOICES'), cross_check=True)
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and not out['result']['two_sources']
    assert [s['source'] for s in out['steps']][-1] == 'INVOICES'
