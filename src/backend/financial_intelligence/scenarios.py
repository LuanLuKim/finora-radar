"""H7. Compare two sets of fee and payout terms over the same past transactions. Nothing is stored or forecast.

Terms are chosen by partner, rail and transaction day. When a transaction has no terms, two different terms or no calendar,
the run stops with the reason and gives no figures: a partial total would look like an answer.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta

from backend.common.calendar import BusinessCalendar
from backend.common.canonical import digest
from backend.common.fee_terms import replaced_ids
from backend.common.money import processing_fee, FEE_ASSUMPTION

MAX_BPS, MAX_DAYS = 10_000, 60


@dataclass(frozen=True)
class Terms:
    policy_id: str
    partner_id: str
    rail: str
    effective_from: date
    effective_to: date | None
    percent_bps: int
    due_days: int                    # business days after the transaction day
    cutoff_hour: int
    fixed_fee_vnd: int = 0
    min_vnd: int | None = None
    max_vnd: int | None = None
    # Trial terms can split on a new date. Their contract identity and amendment links stay intact.
    contract_id: str | None = None
    rail_code: str | None = None
    received_at: str | None = None
    supersedes: str | None = None

    def __post_init__(self):
        processing_fee(0, self.percent_bps, self.fixed_fee_vnd, self.min_vnd, self.max_vnd)
        for name, high in (('percent_bps', MAX_BPS), ('due_days', MAX_DAYS), ('cutoff_hour', 24), ('fixed_fee_vnd', 10**9)):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= high:
                raise ValueError(f'{name} is out of range')

    def covers(self, sale: Sale) -> bool:
        day = sale.captured_at.date()
        return (self.partner_id == sale.partner_id and self.rail == sale.rail and self.effective_from <= day
                and (self.effective_to is None or day <= self.effective_to))


@dataclass(frozen=True)
class Sale:
    order_id: str
    merchant_id: str
    partner_id: str
    rail: str
    amount_vnd: int
    captured_at: datetime
    bank_recorded_vnd: int = 0
    refund_vnd: int = 0


def change_terms(terms: Iterable[Terms], partner_id: str, rail: str, start: date, *, percent_bps: int | None = None,
                 due_days: int | None = None) -> list[Terms]:
    """The running terms with a new rate or payout time from ``start``. Earlier days keep the old terms."""
    new = {k: v for k, v in dict(percent_bps=percent_bps, due_days=due_days).items() if v is not None}
    out, hit = [], False
    for item in terms:
        if (item.partner_id, item.rail) != (partner_id, rail) or (item.effective_to and item.effective_to < start):
            out.append(item)
            continue
        hit = True
        if item.effective_from < start:
            out.append(replace(item, effective_to=start - timedelta(days=1)))
            item = replace(item, policy_id=item.policy_id + '+thử', effective_from=start)
        out.append(replace(item, **new))
    if not hit or not new:
        raise ValueError('the change matches no running terms')
    return out


def _apply(sales: list[Sale], terms: list[Terms], calendar: BusinessCalendar | None) -> tuple[dict, list[dict]]:
    rows, problems = {}, defaultdict(list)
    for sale in sales:
        found = [t for t in terms if t.covers(sale)]
        if any(t.supersedes for t in found):
            links = {t.contract_id: (t.rail_code, t.received_at, t.supersedes)
                     for t in terms if t.partner_id == sale.partner_id and t.rail == sale.rail}
            try:
                ignored = replaced_ids(links, {t.contract_id for t in found})
            except ValueError:
                problems['TERMS_CONFLICT'].append(sale.order_id)
                continue
            found = [t for t in found if t.contract_id not in ignored]
        if calendar is None or len(found) != 1:
            problems['CALENDAR_MISSING' if calendar is None else 'TERMS_CONFLICT' if found else 'TERMS_MISSING'].append(sale.order_id)
            continue
        rule = found[0]
        fee = processing_fee(sale.amount_vnd, rule.percent_bps, rule.fixed_fee_vnd, rule.min_vnd, rule.max_vnd)
        start = calendar.base_day(sale.captured_at, rule.cutoff_hour)
        rows[sale.order_id] = fee, sale.amount_vnd - fee - sale.refund_vnd, calendar.add_business_days(start, rule.due_days)
    return rows, [dict(code=code, order_ids=sorted(found)) for code, found in sorted(problems.items())]


def _totals(rows: dict, as_of: date) -> dict:
    schedule = defaultdict(int)
    for _, net, due in rows.values():
        schedule[due.isoformat()] += net
    due = sum(net for _, net, day in rows.values() if day <= as_of)
    net = sum(row[1] for row in rows.values())
    return dict(fee_vnd=sum(row[0] for row in rows.values()), net_vnd=net, due_vnd=due, not_due_vnd=net - due,
                schedule=dict(sorted(schedule.items())))


def _diff(before: list[Terms], after: list[Terms]) -> list[dict]:
    old, new = ({t.policy_id: asdict(t) for t in group} for group in (before, after))
    out = []
    for key in sorted(old.keys() | new.keys()):
        if key not in old or key not in new:
            out.append(dict(policy_id=key, field='policy', before=key if key in old else None, after=key if key in new else None))
            continue
        out += [dict(policy_id=key, field=name, before=value, after=new[key][name]) for name, value in old[key].items()
                if value != new[key][name]]
    return out


def compare(sales: Iterable[Sale], baseline: Iterable[Terms], scenario: Iterable[Terms], *, as_of: date,
            holidays: frozenset[date] | None, release_id: str) -> dict:
    sales = sorted(sales, key=lambda s: (s.merchant_id, s.order_id))
    if len({s.order_id for s in sales}) != len(sales):
        raise ValueError('one row per order is required')
    baseline, scenario = list(baseline), list(scenario)
    calendar = None if holidays is None else BusinessCalendar(holidays)
    (old, bad_old), (new, bad_new) = _apply(sales, baseline, calendar), _apply(sales, scenario, calendar)
    problems = bad_old + [p for p in bad_new if p not in bad_old]
    spec = [release_id, as_of, [asdict(t) for t in baseline], [asdict(t) for t in scenario], [asdict(s) for s in sales],
            sorted(holidays) if holidays is not None else None]
    out = dict(mode='SIMULATION', scenario_id='SCN-' + digest(spec)[:16], base_release_id=release_id, as_of=as_of.isoformat(),
               status='INSUFFICIENT' if problems else 'OK', problems=problems, policy_diff=_diff(baseline, scenario),
               orders=len(sales), bank_recorded_vnd=sum(s.bank_recorded_vnd for s in sales), baseline=None, scenario=None,
               delta=None, changed_ids=[], changed_orders=0, groups=[], assumptions=[
                   'Cùng tập giao dịch đã có, không dự báo doanh số.', 'Tiền ngân hàng đã ghi nhận giữ nguyên.',
                   'Ngày nhận là ngày dự kiến theo điều khoản và lịch làm việc đang dùng.'])
    if any(t.min_vnd is not None or t.max_vnd is not None for t in (*baseline, *scenario)):
        out['assumptions'].append(FEE_ASSUMPTION)
    if problems:
        return out
    groups = defaultdict(lambda: dict(orders=0, changed_orders=0, fee_delta_vnd=0, net_delta_vnd=0))
    waiting = 0
    for sale in sales:
        (fee0, net0, day0), (fee1, net1, day1) = old[sale.order_id], new[sale.order_id]
        moved = old[sale.order_id] != new[sale.order_id]
        waiting += net1 * (day1 - day0).days
        group = groups[sale.merchant_id, sale.partner_id]
        group['orders'] += 1
        group['changed_orders'] += moved
        group['fee_delta_vnd'] += fee1 - fee0
        group['net_delta_vnd'] += net1 - net0
        if moved:
            out['changed_ids'].append(sale.order_id)
    first, second = _totals(old, as_of), _totals(new, as_of)
    return dict(out, baseline=first, scenario=second, changed_orders=len(out['changed_ids']),
                delta=dict({k: second[k] - first[k] for k in ('fee_vnd', 'net_vnd', 'due_vnd', 'not_due_vnd')}, waiting_vnd_days=waiting),
                groups=[dict(merchant_id=m, partner_id=p, **row) for (m, p), row in sorted(groups.items())])
