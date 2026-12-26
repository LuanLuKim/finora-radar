from itertools import permutations

import pytest

from backend.investigation.credit_trace import Entry, trace


def entry(n, kind, amount, ref='', **kw):
    return Entry('S', str(n), f'2026-12-0{n}T00:00:00+07:00', kind, amount, ref, **kw)


def test_duplicate_and_all_120_orders():
    a, b, r, c, s = (entry(1, 'posted', 200000), entry(2, 'posted', 200000),
                     entry(3, 'reverse', 200000, '2'), entry(4, 'posted', 300000),
                     entry(5, 'reverse', 300000, '4'))
    events = [a, b, r, r, c, s]
    assert [trace('S', 500000, events[:i])['remaining'] for i in range(1, 7)] == [
        300000, 100000, 300000, 300000, 0, 300000]
    final = trace('S', 500000, events)
    assert all(trace('S', 500000, order) == final for order in permutations([a, b, r, c, s]))


@pytest.mark.parametrize('kind', ['temporary', 'posted'])
def test_wait_and_restore_original_kind(kind):
    a, b, c = entry(1, kind, 200000), entry(2, 'reverse', 200000, '1'), entry(3, 'reverse', 200000, '2')
    early = trace('S', 500000, [b])
    assert early['state'] == 'WAITING' and early['remaining'] is None and early['waiting_for'] == ['1']
    assert trace('S', 500000, [b, a])['remaining'] == 500000
    restored = trace('S', 500000, [c, b, a])
    assert restored['remaining'] == (300000 if kind == 'posted' else 500000)
    assert restored['temporary'] == (200000 if kind == 'temporary' else 0)
    assert trace('S', 500000, [a, b, c, entry(4, 'reverse', 1, '2')])['state'] == 'REVIEW'


def test_mixed_balance_and_sequence_rules():
    a = entry(1, 'temporary', 100, seq=1)
    b = entry(2, 'confirm', 40, '1')
    c = entry(3, 'reverse', 100, '1', seq=3)
    d = entry(4, 'reverse', 100, '3')
    result = trace('S', 100, [a, b, c, d])
    assert result['remaining'] == result['temporary'] == 60
    for events in ([a, c], [a, b, entry(3, 'reverse', 30, '1')], [a, entry(2, 'confirm', 101, '1')],
                   [a, entry(1, 'posted', 100)], [a, entry(2, 'posted', 1)], [a, entry(2, 'reverse', 101, '1')]):
        assert trace('S', 100, events)['state'] == 'REVIEW'


def test_reverse_of_a_restoration_never_spends_the_same_credit_twice():
    events = [entry(1, 'posted', 100), entry(2, 'reverse', 100, '1'), entry(3, 'reverse', 60, '2'),
              entry(4, 'reverse', 60, '3')]
    assert trace('S', 100, events)['remaining'] == 100
    assert trace('S', 100, events + [entry(5, 'reverse', 1, '3')])['state'] == 'REVIEW'
