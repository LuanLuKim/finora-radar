"""Business-day calendar (Case Appendix A).

The calendar is *policy input*: weekend days and holidays are passed in, never read
from the system clock. The sandbox calendar is Mon–Fri except 2026-09-02.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta


@dataclass(frozen=True)
class BusinessCalendar:
    holidays: frozenset[date]
    weekend: frozenset[int] = frozenset({5, 6})  # Saturday, Sunday (date.weekday())

    def is_business_day(self, d: date) -> bool:
        return d.weekday() not in self.weekend and d not in self.holidays

    def next_business_day(self, d: date) -> date:
        d = d + timedelta(days=1)
        while not self.is_business_day(d):
            d = d + timedelta(days=1)
        return d

    def add_business_days(self, d: date, n: int) -> date:
        if n < 0:
            raise ValueError("negative business-day offsets are not supported")
        for _ in range(n):
            d = self.next_business_day(d)
        return d

    def base_day(self, t: datetime, cutoff_hour: int) -> date:
        """Day the payout clock starts.

        A transaction on a business day strictly before ``cutoff_hour`` (local time)
        starts that day; otherwise it starts on the next business day.
        ``cutoff_hour`` 24 means "no cutoff within the day".
        """
        if t.tzinfo is None:
            raise ValueError("base_day requires an offset-aware datetime")
        d = t.date()
        if self.is_business_day(d) and t.hour < cutoff_hour:
            return d
        return self.next_business_day(d)

    def business_days_between(self, start: date, end: date) -> int:
        """Number of business days in (start, end]. Negative if end < start."""
        if end < start:
            return -self.business_days_between(end, start)
        n, d = 0, start
        while d < end:
            d = d + timedelta(days=1)
            if self.is_business_day(d):
                n += 1
        return n
