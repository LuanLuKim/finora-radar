"""Order work by customer money, deadline risk, then exposure."""
from datetime import date, datetime
from typing import Protocol

from backend.common.calendar import BusinessCalendar
from backend.contracts import CaseRef

class DeadlineFinding(Protocol):
    @property
    def code(self) -> str: ...

    @property
    def details(self) -> dict: ...

def policy_day(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).date()
        except ValueError:
            return None
    return None

def response_deadline(findings: tuple[DeadlineFinding, ...]) -> tuple[date | None, bool]:
    tracked = [item for item in findings if item.code in {'CHARGEBACK', 'PAYOUT_NETTING'}]
    dates = [policy_day(item.details.get('acquirer_response_deadline') or item.details.get('claim_deadline')
                        or item.details.get('response_deadline')) for item in tracked]
    return min(dates) if dates and all(day is not None for day in dates) else None, bool(tracked)


def deadline_at_risk(deadline: date | None, today: date, calendar: BusinessCalendar, *, tracked: bool) -> bool:
    """R07: a tracked response is urgent when its deadline is unknown or within two business days."""
    return tracked and (deadline is None or deadline <= calendar.add_business_days(today, 2))


def priority_rank(case: CaseRef, deadline_risk: bool) -> int:
    return 1 if case.customer_money else 2 if deadline_risk else 3


def priority_key(case: CaseRef, deadline: str | None, deadline_risk: bool) -> tuple:
    return (priority_rank(case, deadline_risk), deadline or ('' if deadline_risk else date.max.isoformat()),
            -(case.amount_at_stake_vnd or 0), case.case_key)
