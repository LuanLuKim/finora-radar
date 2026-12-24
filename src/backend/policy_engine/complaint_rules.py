"""Deadlines for one payment complaint, as typed rules. Code only: a model may point at a clause, it never sets a date here.

Each rule names its clause and the exact words it rests on. ``reviewed_by`` stays empty until a person in charge approves it.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from backend.common.calendar import BusinessCalendar


@dataclass(frozen=True)
class Rule:
    rule_id: str
    passage_id: str
    quote: str
    days: int
    unit: str                        # business | calendar
    title: str
    reviewed_by: str | None = None


RULES = {r.rule_id: r for r in (
    Rule('FILE', 'TT15-D6-K2', 'không ít hơn 60 ngày kể từ ngày phát sinh giao dịch', 60, 'calendar', 'Thời hạn khách được đề nghị tra soát, khiếu nại'),
    Rule('RESOLVE', 'TT15-D6-K3C', 'không quá 30 ngày làm việc kể từ ngày tiếp nhận được yêu cầu khiếu nại', 30, 'business', 'Hạn xử lý khiếu nại'),
    Rule('COMPENSATE', 'TT15-D6-K4A', 'tối đa 05 ngày làm việc kể từ ngày thông báo kết quả', 5, 'business', 'Hạn bồi hoàn tổn thất'),
    Rule('AGREE', 'TT15-D6-K4B', 'trong vòng 15 ngày làm việc tiếp theo', 15, 'business', 'Hạn thỏa thuận khi chưa rõ lỗi bên nào'),
)}
# Days off announced for the state sector. A company may choose other days for Tết, so the source is always shown with the date.
COVERS = (date(2026, 9, 3), date(2027, 3, 31))
CALENDAR = BusinessCalendar(frozenset({date(2026, 11, 24), date(2027, 1, 1), *(date(2027, 2, d) for d in (4, 5, 8, 9, 10))}))
CALENDAR_SOURCE = 'Lịch nghỉ công bố cho công chức, 9/2026 đến 3/2027. Đơn vị có thể có lịch khác.'
SOON = 5


def _known(day: date) -> bool:
    return COVERS[0] <= day <= COVERS[1]


def _after(start: date, days: int) -> date | None:
    if not _known(start):
        return None
    end = CALENDAR.add_business_days(start, days)
    return end if _known(end) else None


def resolve_clock(received: date, today: date, *, closed_on: date | None = None) -> dict:
    """How long is left to answer. The day of receipt is not counted, and the last day still counts as in time."""
    due = _after(received, RULES['RESOLVE'].days)
    out = dict(rule_id='RESOLVE', received=received.isoformat(), today=today.isoformat(), due=due and due.isoformat(), days_left=None, agree_by=None,
               calendar=CALENDAR_SOURCE)
    if due is None:
        return dict(out, status='NO_CALENDAR')
    if closed_on is not None:
        return dict(out, status='CLOSED_IN_TIME' if closed_on <= due else 'CLOSED_LATE')
    if today > due:
        agree = _after(due, RULES['AGREE'].days)
        late = -CALENDAR.business_days_between(due, today) if _known(today) else None
        return dict(out, status='OVERDUE', days_left=late, agree_by=agree and agree.isoformat())
    left = CALENDAR.business_days_between(today, due)
    return dict(out, status='DUE_SOON' if left <= SOON else 'ON_TIME', days_left=left)


def within_filing_floor(charged: date, received: date) -> bool | None:
    """True inside the shortest window the rule allows. Beyond it the provider's own terms decide, so the answer is unknown."""
    return True if received <= charged + timedelta(days=RULES['FILE'].days) else None
