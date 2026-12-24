"""B1 to B6."""
import pytest

from backend.investigation.evidence_planner import Document, follow, rank_next, separated

H = ['A', 'B', 'C', 'D']


def doc(key, cost=1, shows='wxyz', **kw):
    return Document(key, kw.pop('source', key), cost, dict(zip(H, shows)), **kw)


def test_b1_nothing_more_is_read_when_the_evidence_is_enough():
    called = []
    out = follow(['A'], [doc('E1')], called.append)
    assert out['status'] == 'EXPLAINED' and out['cost_units'] == 0 and not called


def test_b2_a_missing_mandatory_document_comes_first():
    plan = rank_next(H, [doc('CHEAP'), doc('HANDOVER', cost=5, shows='xxxy', mandatory=True)], [], 10)
    assert plan['next']['evidence_id'] == 'HANDOVER' and plan['missing_mandatory'] == ['HANDOVER']
    assert rank_next(['A'], [doc('HANDOVER', mandatory=True)], [], 10)['stop_reason'] is None


def test_b3_two_copies_of_one_source_count_once():
    copies = [doc('E1', source='S'), doc('E2', source='S')]
    assert [r['evidence_id'] for r in rank_next(H, copies, [], 9)['ranking']] == ['E1']
    assert rank_next(H, copies, ['E2'], 9)['ranking'] == []


def test_b4_a_source_out_of_reach_is_never_read_or_named():
    called = []
    documents = [doc('SECRET', permitted=False, title='Hồ sơ khác'), doc('E1', shows='xxyy')]
    plan = rank_next(H, documents, [], 9)
    assert plan['restricted_exists'] and 'SECRET' not in str(plan) and 'Hồ sơ khác' not in str(plan)
    follow(H, documents, lambda e: called.append(e) or 'x')
    assert called == ['E1']


def test_b5_two_conflicting_amendments_go_to_a_person():
    # Both amendments show the same thing under every explanation, so neither date nor order can decide.
    same = [doc('OLD', shows='xxxx'), doc('NEW', shows='xxxx')]
    out = follow(H, same, lambda e: 'x')
    assert out['status'] == 'UNKNOWN' and out['cause'] is None and out['stop_reason'] == 'UNKNOWN_NO_USEFUL_SOURCE'


def test_b6_an_empty_answer_is_not_asked_again():
    called = []
    out = follow(H, [doc('CHEAP'), doc('NEXT', cost=2)], lambda e: called.append(e) or None if e == 'CHEAP' else (called.append(e) or 'x'))
    assert called == ['CHEAP', 'NEXT'] and out['cause'] == 'B'


def test_score_ties_and_budget():
    assert separated(H, doc('E', shows='xxyy')) == 4 and separated(H, doc('E', shows='xyyy')) == 3
    assert rank_next(H, [doc('E2'), doc('E1')], [], 9)['next']['evidence_id'] == 'E1'
    assert rank_next(H, [doc('E1')], [], 0)['stop_reason'] == 'BUDGET_EXHAUSTED'


@pytest.mark.parametrize('steps', [1, 3])
def test_the_step_limit_ends_in_unknown(steps):
    documents = [doc(f'E{i}', shows='xxxy' if i else 'xxyy') for i in range(5)]
    out = follow(H, documents, lambda e: 'x', steps=steps)
    assert len(out['steps']) <= steps and out['status'] == 'UNKNOWN'
