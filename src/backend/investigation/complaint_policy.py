"""What the rules say about one complaint: its deadline, the clause behind it and the notices of its partner."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone

from backend.knowledge import passages
from backend.policy_engine import complaint_rules as rules

VN = timezone(timedelta(hours=7))
SHOWN = ('passage_id', 'title', 'where', 'text', 'kind', 'synthetic', 'source_url', 'checked_on', 'valid_from', 'valid_to')


def _day(instant: str) -> date:
    """The local day of an instant. A complaint received at 06:00 in Hanoi belongs to that day, not to the one before in UTC."""
    return datetime.fromisoformat(instant).astimezone(VN).date()


def _show(passage: Mapping) -> dict:
    return {k: passage[k] for k in SHOWN}


def guidance(rows: Iterable[Mapping], complaint: Mapping, now: str, *, closed_at: str | None = None, brief: bool = False) -> dict:
    received = _day(complaint['opened_at'])
    clock = rules.resolve_clock(received, _day(now), closed_on=_day(closed_at) if closed_at else None)
    if brief:
        return {k: clock[k] for k in ('status', 'due', 'days_left')}
    rule, rows = rules.RULES['RESOLVE'], list(rows)
    seen = passages.visible(rows, on=received, merchant_id=complaint['merchant_id'], partner_id=complaint['partner_id'])
    return dict(clock=clock, clause=_show(next(p for p in rows if p['passage_id'] == rule.passage_id)), quote=rule.quote, reviewed=rule.reviewed_by is not None,
                within_filing_floor=rules.within_filing_floor(min(_day(n[1]) for n in complaint['notices']), received),
                notices=[_show(p) for p in seen if p['kind'] == 'PARTNER_NOTICE'])


def look_up(rows: Iterable[Mapping], complaint: Mapping, query: str) -> dict:
    found = passages.search(rows, query, on=_day(complaint['opened_at']), merchant_id=complaint['merchant_id'], partner_id=complaint['partner_id'], limit=3)
    return dict(query=query, passages=[_show(p) for p in found])


def say(clock: Mapping) -> str:
    if clock['due'] is None:
        return 'Chưa có lịch nghỉ lễ cho khoảng thời gian này nên chưa tính được hạn.'
    return f"Tiếp nhận {clock['received']}, hạn xử lý {clock['due']}, tính tới {clock['today']}."
