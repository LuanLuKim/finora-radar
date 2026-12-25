"""Two complaints are alike when they met the same obstacle. Looking the same is not enough."""
from backend.investigation import mei_similar as s


def seen(partner='P01', bad=(), conflict=None, misread=False, charged=2, timing='trong tháng'):
    return dict(partner_id=partner, bad=set(bad), conflict=conflict, misread=misread, charged=charged, timing=timing)


def case(cid, *runs, verified=None):
    return dict(case_id=cid, verified=verified, runs=[dict(run=i, facts=f, verdict=v, refuted=r, good=g) for i, (f, v, r, g) in enumerate(runs, 1)])


STALE = ('ALLOCATION', 'STALE')
ME = seen(bad=[STALE])


def test_the_same_partner_and_count_alone_are_not_similar():
    assert s.similar(ME, [case('A', (seen(), 'DOUBLE_CHARGE', False, ['LEDGER']))]) == []
    assert s.similar(seen(), [case('A', (seen(), 'DOUBLE_CHARGE', False, ['LEDGER']))]) == []


def test_the_link_is_explained_and_the_ending_says_what_helped():
    old = case('A', (ME, None, False, ['LEDGER']), (seen(), 'DOUBLE_CHARGE', False, ['LEDGER', 'ALLOCATION']))
    [found] = s.similar(ME, [old])
    assert [r['kind'] for r in found['relations']] == ['SOURCE', 'PARTNER', 'CHARGES', 'TIMING'] and found['run'] == 1
    assert (found['verdict'], found['helped_by'], found['overturned']) == ('DOUBLE_CHARGE', ['ALLOCATION'], False)


def test_an_overturned_answer_is_told_and_never_used_as_the_ending():
    [found] = s.similar(ME, [case('A', (ME, 'TWO_OBLIGATIONS', True, ['INVOICES']))])
    assert found['overturned'] is True and found['verdict'] is None


def test_more_shared_obstacles_come_first_and_the_list_is_short():
    both = seen(bad=[STALE, ('LEDGER', 'LAGGING')])
    cases = [case(c, (ME, None, False, [])) for c in 'ABCD'] + [case('Z', (both, None, False, []))]
    assert [x['case_id'] for x in s.similar(both, cases)] == ['Z', 'A', 'B']


def test_a_conflict_is_linked_only_to_the_same_kind_of_conflict():
    a, b = seen(conflict='charges', charged=None), seen(conflict='links')
    assert s.relations(a, b) == [] and s.relations(a, dict(a, partner_id='P09'))[0]['kind'] == 'CONFLICT'


def test_the_past_is_only_counted_and_only_when_there_is_enough_of_it():
    old = lambda verdict, **k: dict(verified=verdict, facts=seen(bad=[STALE], **k))
    four = [old('DOUBLE_CHARGE')] * 3 + [old('TWO_OBLIGATIONS')]
    assert s.precedent(ME, four) is None and s.precedent(ME, four + [old('DOUBLE_CHARGE', partner='P02')]) is None
    assert s.precedent(ME, four + [old('DOUBLE_CHARGE')]) == dict(cases=5, verdicts=dict(DOUBLE_CHARGE=4, TWO_OBLIGATIONS=1))
    assert s.precedent(ME, four + [old('REVERSED', charged=1)]) is None                       # another number of charges is another situation
