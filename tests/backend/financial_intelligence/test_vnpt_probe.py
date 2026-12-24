"""D1 to D6. A wrong rule needs a concrete counterexample, a right rule must not be blocked."""
import copy
from datetime import date

import pytest
from tests_vnpt import CONFIG, candidate, reference_rows, rule

from backend.financial_intelligence.rule_probe import backtest, check, probe
from scripts.vnpt import oracle

MUTANTS = oracle.rule_mutations(CONFIG)


def blocked(**changes):
    out = probe(rule(), candidate(**changes))
    assert out['verdict'] == 'BLOCKED' and out['input_rows'] and len(out['input_rows']) <= out['rows_before_shrinking']
    assert oracle.violates(out['input_rows'], MUTANTS[-2]['candidate'], {**MUTANTS[-2]['candidate'], **changes})
    return out


def test_d1_missing_rail_condition_breaks_another_rail():
    out = blocked(rail=None)
    assert out['violation']['code'] == 'OUTSIDE_SCOPE_CHANGED' and out['input_rows'][0]['rail'] != 'VIETQR'


def test_d1_history_alone_does_not_show_the_problem():
    assert backtest(reference_rows(), rule(), candidate(rail=None))['passes_history']


def test_d2_wrong_start_date_is_caught_on_the_edge():
    assert blocked(effective_from='2026-09-30')['input_rows'][0]['day'] == '2026-09-30'
    out = blocked(effective_from='2026-10-02')
    assert out['violation']['code'] == 'IN_SCOPE_MISSED' and out['input_rows'][0]['day'] == '2026-10-01'


def test_d3_missing_partner_condition_uses_another_partner():
    assert blocked(partner_id=None)['input_rows'][0]['partner_id'] != 'P01'


def test_d4_repeated_prefix_is_removed_once():
    out = blocked(strips=2)
    assert out['violation']['code'] == 'PREFIX_REMOVED_WRONGLY' and out['input_rows'][0]['code'].startswith('QR-QR-')


def test_d5_one_target_is_never_used_twice():
    out = blocked(on_ambiguous='first')
    assert out['violation']['code'] == 'AMBIGUOUS_PAIR_CHOSEN'
    assert {p['status'] for p in out['old_pairs'].values()} == {'AMBIGUOUS'}


def test_d6_equal_targets_stay_ambiguous_in_any_order():
    from backend.financial_intelligence.change_impact import RefRow, build_index, decide
    rows = [RefRow('A', 'internal', 'O1', 'P01', 'VIETQR', '7', 100, date(2026, 10, 3)),
            RefRow('B', 'internal', 'O2', 'P01', 'VIETQR', '7', 100, date(2026, 10, 3)),
            RefRow('C', 'partner', None, 'P01', 'VIETQR', 'QR-7', 100, date(2026, 10, 3))]
    for order in (rows, rows[::-1]):
        assert {decide(build_index(order), o, rule()).status for o in ('O1', 'O2')} == {'AMBIGUOUS'}
        assert check(order, rule(), candidate()) is None and check(order, rule(), candidate(on_ambiguous='first'))


@pytest.mark.parametrize('row', MUTANTS, ids=lambda r: r['mutant_id'])
def test_every_mutant_is_judged_as_labelled(row):
    approved = rule(effective_to=row.get('approved_effective_to'))
    assert probe(approved, candidate(**row['candidate']))['verdict'] == ('REVIEW_REQUIRED' if row['valid'] else 'BLOCKED')


def test_same_seed_gives_the_same_answer_and_input_is_untouched():
    a, b = rule(), candidate(rail=None)
    kept = copy.deepcopy((a, b))
    assert probe(a, b, seed=5) == probe(a, b, seed=5) and (a, b) == kept


def test_running_out_of_time_is_inconclusive():
    ticks = iter(range(100))
    assert probe(rule(), candidate(), clock=lambda: next(ticks))['verdict'] == 'INCONCLUSIVE'
