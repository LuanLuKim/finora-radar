"""Deadlines come from typed rules and a stated calendar. Outside the calendar there is no date, not a guess."""
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from backend.policy_engine import complaint_rules as rules

TEXTS = {p['passage_id']: p['text'] for p in json.loads(
    (Path(__file__).resolve().parents[3] / 'datasets/vnpt/policy-passages.json').read_text(encoding='utf-8'))}


def by_hand(start, days):
    """A second count, written apart from the product."""
    off = {date(2026, 11, 24), date(2027, 1, 1), *(date(2027, 2, d) for d in (4, 5, 8, 9, 10))}
    while days:
        start += timedelta(days=1)
        days -= start.weekday() < 5 and start not in off
    return start


def test_thirty_working_days_skip_weekends_and_both_holidays():
    clock = rules.resolve_clock(date(2026, 11, 19), date(2026, 12, 2))
    assert clock['due'] == '2027-01-04' == by_hand(date(2026, 11, 19), 30).isoformat()
    assert clock['days_left'] == 22 and clock['status'] == 'ON_TIME'


@pytest.mark.parametrize('offset', range(0, 100, 7))
def test_every_start_agrees_with_the_count_by_hand(offset):
    start = date(2026, 9, 10) + timedelta(days=offset)
    assert rules.resolve_clock(start, start)['due'] == by_hand(start, 30).isoformat()


def test_the_last_day_is_still_in_time_and_the_next_is_not():
    at = lambda day: rules.resolve_clock(date(2026, 11, 19), day)
    assert (at(date(2027, 1, 4))['status'], at(date(2027, 1, 4))['days_left']) == ('DUE_SOON', 0)
    late = at(date(2027, 1, 5))
    assert late['status'] == 'OVERDUE' and late['days_left'] == -1
    assert late['agree_by'] == by_hand(date(2027, 1, 4), 15).isoformat() and at(date(2027, 1, 4))['agree_by'] is None


@pytest.mark.parametrize('start', [date(2026, 8, 3), date(2027, 3, 20)])
def test_without_a_calendar_there_is_no_date(start):
    clock = rules.resolve_clock(start, start)
    assert clock['status'] == 'NO_CALENDAR' and clock['due'] is None and clock['days_left'] is None


def test_an_answer_stops_the_clock():
    clock = rules.resolve_clock(date(2026, 11, 19), date(2027, 2, 1), closed_on=date(2026, 12, 1))
    assert clock['status'] == 'CLOSED_IN_TIME' and rules.resolve_clock(date(2026, 11, 19), date(2027, 2, 1), closed_on=date(2027, 1, 5))['status'] == 'CLOSED_LATE'


def test_the_window_to_complain_is_never_shorter_than_sixty_days():
    assert rules.within_filing_floor(date(2026, 11, 1), date(2026, 12, 31)) is True
    assert rules.within_filing_floor(date(2026, 11, 1), date(2027, 1, 1)) is None        # beyond the floor the provider's own rule decides


def test_each_rule_rests_on_words_that_are_in_its_clause():
    for rule in rules.RULES.values():
        assert rule.quote in TEXTS[rule.passage_id] and f'{rule.days:02d}' in rule.quote, rule.rule_id
        assert rule.reviewed_by is None                                                    # nobody from legal has approved these yet
