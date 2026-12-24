"""S06 Channel & partner analytics (C02 §4 S06). Observational only, no simulation."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from backend.policy_catalog import PolicySnapshot
from backend.data_integration.models import Record

from .actuals import OrderActuals
from .diagnosis import Diagnosis
from .forecast import clock_day, clock_time, primary_capture
from .matching import MatchIndex
from .model import Dim


def _age_band(calendar, grace, cut):
    """Review after grace weekly (5 business days) and at month close (~4 weeks).

    These are review intervals only. Neither changes the contractual due date.
    A weekend immediately after grace may have zero elapsed business days.
    """
    if grace is None or grace >= cut:
        return "unknown"
    days = calendar.business_days_between(grace, cut)
    return "0-5" if days <= 5 else "6-20" if days <= 20 else ">20"


def _ordinary_payout(order, state, actual):
    """One original payout per invoice, excluding cash, cancellations and refund cases."""
    captures = actual.ok_captures
    return bool(captures and all(p.get("method_code") != "CASH" for p in captures)
                and (len(captures) == 1 or len(captures) == len(state.expected.capture_schedule))
                and not order.get("cancelled_at") and order.get("fulfillment_status") != "cancelled"
                and not state.customer_refund_gross_vnd and not actual.refunds_completed
                and (state.expected.contractual_net_vnd or 0) > 0)


def _payout_day(receipts, state, actual):
    # A later chargeback is a separate obligation, not a late initial payout.
    if state.attributed_receipt_vnd is None:
        return None
    original = receipts.copy()
    for debit in actual.provider_debits:
        day = debit.get("booking_date")
        if day in original:
            original[day] -= debit.get("amount_vnd")
    return _full_receipt_day(original, state.expected.contractual_net_vnd)


def _pct(values: list[int], q: float) -> int | None:
    if not values:
        return None
    v = sorted(values)
    idx = max(0, min(len(v) - 1, int(round(q * (len(v) - 1)))))
    return v[idx]


def compute_metrics(ix: MatchIndex, diag: Diagnosis, policy: PolicySnapshot, as_of) -> dict:
    cal = policy.calendar
    groups: dict[str, dict] = defaultdict(lambda: {
        "orders": 0, "captured_vnd": 0, "received_orders": 0, "received_vnd": 0, "fee_vnd": 0, "fee_base_vnd": 0,
        "durations": [], "on_time": 0, "with_due": 0, "exception_orders": 0, "open_shortfall_vnd": 0,
        "open_excess_vnd": 0, "transit_vnd": 0, "ageing": {"0-5": 0, "6-20": 0, ">20": 0}})
    state_by_order = {s.order_id: s for s in diag.orders}
    fin_by_key = {f.finding_key: f for f in diag.findings}
    imp_by_finding: dict[str, list] = defaultdict(list)
    for i in diag.impacts:
        imp_by_finding[i.impact_key.rsplit(":", 2)[0]].append(i)

    for oid in sorted(ix.orders):
        pay, ok = primary_capture(ix, oid)
        if pay is None:
            continue
        provider, method = _capture_rail(ok or [pay])
        g = groups[f"{provider or 'unknown'}/{method or 'unknown'}"]
        st = state_by_order[oid]
        a = diag.actuals[oid]
        f = diag.expected[oid]
        g["orders"] += 1
        g['captured_vnd'] += sum(row.get('amount_vnd') or 0 for row in ok)
        receipts, _first_days = _receipt_events(ix, a, as_of)
        eligible = _ordinary_payout(ix.orders[oid], st, a)
        paid_day = _payout_day(receipts, st, a) if eligible else None
        if eligible and f.expected_payout_date and f.expected_payout_date <= as_of:
            g["with_due"] += 1
            g["on_time"] += paid_day is not None and paid_day <= f.expected_payout_date
        if paid_day is not None and st.attributed_receipt_vnd is not None and not st.customer_refund_gross_vnd:
            g["received_orders"] += 1
            comps = a.components()
            g["received_vnd"] += sum(comps.values())
            t = clock_time(ix.orders[oid], pay)[0]
            if t and paid_day >= t.date():
                g["durations"].append(max(0, cal.business_days_between(clock_day(policy, pay, f, t), paid_day)))
        fees = _Segment()
        _observe_deductions(fees, ix, a, method, as_of, f.components)
        g["fee_vnd"] += fees.fee
        g["fee_base_vnd"] += fees.fee_base
        fs = [fin_by_key[k] for k in st.finding_keys]
        if any(x.is_exception for x in fs):
            g["exception_orders"] += 1
        for x in fs:
            if not x.is_exception:
                continue
            for i in imp_by_finding.get(x.finding_key, ()):
                if i.dimension is Dim.SHORTFALL:
                    g["open_shortfall_vnd"] += i.amount_vnd or 0
                    bucket = _age_band(cal, f.due_with_grace, as_of)
                    if st.money_state == "short" and f.expected_payout_date and bucket != "unknown":
                        g["ageing"][bucket] += i.amount_vnd or 0
                elif i.dimension is Dim.EXCESS:
                    g["open_excess_vnd"] += i.amount_vnd or 0
        g["transit_vnd"] += st.transit_vnd or 0

    out = {}
    for k, g in sorted(groups.items()):
        d = g.pop("durations")
        out[k] = {**g,
                  "match_rate_count": round(g["received_orders"] / g["orders"], 4) if g["orders"] else None,
                  "effective_fee_bps": round(g["fee_vnd"] * 10000 / g["fee_base_vnd"], 1) if g["fee_base_vnd"] else None,
                  "settlement_bd_median": _pct(d, 0.5), "settlement_bd_p90": _pct(d, 0.9), "settlement_n": len(d),
                  "on_time_rate": round(g["on_time"] / g["with_due"], 4) if g["with_due"] else None,
                  "exception_rate": round(g["exception_orders"] / g["orders"], 4) if g["orders"] else None}
    non_sales: dict[str, dict] = defaultdict(lambda: {"count": 0, "amount_vnd": 0})
    for c in ix.bank_class.values():
        if not c.is_sales:
            non_sales[c.label]["count"] += 1
            non_sales[c.label]["amount_vnd"] += c.amount_vnd
    return {"by_provider_method": out, "non_sales_bank_lines": dict(sorted(non_sales.items())),
            "period_costs_vnd": sum(l.get("amount_vnd") for l in ix.period_lines),
            "channel_baseline": channel_baseline(ix, diag, policy, as_of)}


def _observed(value: int | float | None, unit: str, sample_size: int) -> dict:
    return dict(value=value, unit=unit, basis="observed", sample_size=sample_size)


def _rate(numerator: int, denominator: int, count: int, unit: str = "fraction", scale: int = 1) -> dict:
    value = round(numerator * scale / denominator, 4) if denominator else None
    return dict(_observed(value, unit, count), numerator=numerator, denominator=denominator)


def _week(day: date) -> str:
    return (day - timedelta(days=day.weekday())).isoformat()


def _receipt_events(ix: MatchIndex, actual: OrderActuals, as_of: date) -> tuple[dict[date, int], list[date]]:
    amounts: dict[date, int] = defaultdict(int)
    paid_days = []
    recorded = set()
    for line in actual.received_lines:
        sid = line.get("settlement_id")
        if sid in ix.netted_settlements:
            continue
        if sid in ix.unbalanced_settlements or len(ix.bank_by_settlement[sid]) > 1:
            if ix.sole_order(sid) == actual.order_id:
                if sid not in recorded:
                    for bank in ix.bank_by_settlement[sid]:
                        day = bank.get("booking_date")
                        if day is not None and day <= as_of:
                            amounts[day] += bank.get("amount_vnd")
                            if bank.get("amount_vnd") > 0:
                                paid_days.append(day)
                    recorded.add(sid)
                continue
            if sid in ix.unbalanced_settlements:
                continue
        day = ix.settlement_bank[sid].get("booking_date")
        if day is not None and day <= as_of:
            amount = line.get("amount_vnd")
            amounts[day] += amount
            if line.get("line_type") == "sale" and amount > 0:
                paid_days.append(day)
    for bank in actual.transfer_credits + actual.provider_debits:
        day = bank.get("booking_date")
        if day is not None and day <= as_of:
            amounts[day] += bank.get("amount_vnd")
            if bank.get("amount_vnd") > 0:
                paid_days.append(day)
    return amounts, paid_days

def _full_receipt_day(receipts: dict[date, int], expected_net: int | None) -> date | None:
    if expected_net is None or expected_net <= 0:
        return None
    balance, fully_covered = 0, None
    for day, amount in sorted(receipts.items()):
        balance += amount
        if balance < expected_net:
            fully_covered = None
        elif fully_covered is None:
            fully_covered = day
    return fully_covered

def _capture_rail(captures: list[Record]) -> tuple[str | None, str | None]:
    rails = {(row.get('provider_code'), row.get('method_code')) for row in captures}
    return next(iter(rails)) if len(rails) == 1 else (None, None)


@dataclass
class _Segment:
    ageing_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    ordinary_count: int = 0
    ordinary_paid: int = 0
    ordinary_fee: int = 0
    assumed_rails: int = 0
    transit: int = 0
    orders: int = 0
    captures: int = 0
    matched: int = 0
    captured_value: int = 0
    matched_value: int = 0
    exceptions: int = 0
    receipt_orders: int = 0
    partial_receipt_orders: int = 0
    receipts: int = 0
    eligible_receipts: int = 0
    eligible_receipt_orders: int = 0
    sales: int = 0
    sales_orders: int = 0
    fee_base: int = 0
    fee: int = 0
    fee_samples: int = 0
    known_exposure: int = 0
    exposure: int = 0
    shortfall: int = 0
    excess: int = 0
    ageing: dict[str, int] = field(default_factory=lambda: {"0-5": 0, "6-20": 0, ">20": 0, "unknown": 0})
    shortfall_ageing: dict[str, int] = field(default_factory=lambda: {"0-5": 0, "6-20": 0, ">20": 0, "unknown": 0})
    excess_ageing: dict[str, int] = field(default_factory=lambda: {"0-5": 0, "6-20": 0, ">20": 0, "unknown": 0})
    deductions: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    trend: dict[str, dict[str, int]] = field(default_factory=lambda: defaultdict(
        lambda: dict(orders=0, exception_orders=0, sales_revenue_vnd=0, receipts_vnd=0)))
    elapsed_business: list[int] = field(default_factory=list)
    elapsed_calendar: list[int] = field(default_factory=list)
    sla_days: list[int] = field(default_factory=list)
    with_sla: int = 0
    on_time: int = 0

    def payload(self, window_days: int) -> dict:
        return dict(metrics={
            "order_count": _observed(self.orders, "orders", self.orders),
            "match_rate": _rate(self.matched, self.captures, self.captures),
            "match_rate_by_value": _rate(self.matched_value, self.captured_value, self.captures),
            "exception_rate": _rate(self.exceptions, self.orders, self.orders),
            "effective_fee_bps": _rate(self.fee, self.fee_base, self.fee_samples, "bps", 10000),
            "processing_volume_vnd": _observed(self.fee_base, "VND", self.fee_samples),
            "partial_receipt_orders": _observed(self.partial_receipt_orders, "orders", self.captures),
            "sla_on_time_rate": _rate(self.on_time, self.with_sla, self.with_sla),
            "settlement_business_days": _observed(_pct(self.elapsed_business, .5), "business_days",
                                                   len(self.elapsed_business)),
            "settlement_business_days_p90": _observed(_pct(self.elapsed_business, .9), "business_days",
                                                       len(self.elapsed_business)),
            "sla_business_days": _observed(_pct(self.sla_days, .5), "business_days", len(self.sla_days)),
            "settlement_calendar_days": _observed(_pct(self.elapsed_calendar, .5), "calendar_days",
                                                   len(self.elapsed_calendar)),
            "sales_revenue_vnd": _observed(self.sales, "VND", self.sales_orders),
            "receipts_vnd": _observed(self.receipts, "VND", self.receipt_orders),
            "daily_receipts_vnd": _rate(self.receipts, window_days if self.receipt_orders else 0,
                                        self.receipt_orders, "VND/calendar_day"),
            "daily_eligible_receipts_vnd": _rate(self.eligible_receipts, window_days if self.eligible_receipt_orders else 0,
                                                 self.eligible_receipt_orders, "VND/calendar_day"),
            "open_exposure_vnd": _observed(self.exposure, "VND", self.known_exposure),
            "open_shortfall_vnd": _observed(self.shortfall, "VND", self.known_exposure),
            "open_excess_vnd": _observed(self.excess, "VND", self.known_exposure),
        }, deductions_vnd=dict(sorted(self.deductions.items())), ageing_vnd=self.ageing,
            shortfall_ageing_counts=dict(self.ageing_counts), transit_vnd=self.transit,
            ordinary_payouts=dict(count=self.ordinary_count, base_vnd=self.ordinary_paid,
                                  fee_vnd=self.ordinary_fee, assumed_rails=self.assumed_rails),
            shortfall_ageing_vnd=self.shortfall_ageing, excess_ageing_vnd=self.excess_ageing,
            exposure_unknown_orders=self.orders - self.known_exposure,
            trend=[dict(week_start=week, **values) for week, values in sorted(self.trend.items())])


def _observe_deductions(segment: _Segment, ix: MatchIndex, actual: OrderActuals, method: str | None,
                        as_of: date, expected: dict | None) -> None:
    # A partial customer payment can incur real fees without creating a full payout forecast.
    captures = actual.ok_captures or [p for p in actual.captures if p.get('status') == 'partial']
    for line in actual.received_lines:
        if line.get("settlement_id") in ix.netted_settlements:
            continue
        day = ix.settlement_bank[line.get("settlement_id")].get("booking_date")
        amount = line.get("amount_vnd")
        if day is not None and day <= as_of and amount < 0:
            segment.deductions[line.get("line_type")] -= amount
    if captures and method:
        primary = captures[0]
        rail = primary.get("provider_code"), primary.get("method_code")
        for capture in captures:
            if (capture.get("provider_code"), capture.get("method_code")) != rail:
                continue
            eligible_lines = [line for line in actual.received_lines
                              if capture.get("provider_txn_id")
                              and line.get("provider_code") == capture.get("provider_code")
                              and line.get("settlement_id") in ix.settlement_bank
                              and line.get("provider_txn_id") == capture.get("provider_txn_id")
                              and (day := ix.settlement_bank[line.get("settlement_id")].get("booking_date"))
                              and day <= as_of]
            sale = sum(line.get("amount_vnd") for line in eligible_lines if line.get("line_type") == "sale")
            fees = [line.get("amount_vnd") for line in eligible_lines if line.get("line_type") == "payment_fee"]
            paid = capture.get('amount_vnd')
            zero_fee = expected and expected.get("payment_fee") == 0
            if sale > 0 and (fees or zero_fee) and paid is not None and paid > 0:
                segment.fee_base += paid
                segment.fee -= sum(fees)
                segment.fee_samples += 1


def channel_baseline(ix: MatchIndex, diag: Diagnosis, policy: PolicySnapshot, as_of: date) -> dict:
    """Project C02-linked order, payout and credit observations by channel."""
    groups: dict[tuple[str, str, str], _Segment] = defaultdict(_Segment)
    daily = defaultdict(lambda: defaultdict(int))
    daily_rails = defaultdict(int)
    days: set[date] = set()
    findings = {finding.finding_key: finding for finding in diag.findings}
    for state in diag.orders:
        order = ix.orders[state.order_id]
        order_time = order.get("order_time")
        if order_time is None or order_time.date() > as_of:
            continue
        order_day = order_time.date()
        cohort = daily[order_day, state.channel_code or 'unknown']
        net = state.expected.contractual_net_vnd
        if net is not None:
            cohort['due_vnd'] += net
        cohort['within_vnd'] += state.transit_vnd
        cohort['overdue_vnd'] += max(0, state.open_exposure_vnd or 0) if state.money_state == 'short' else 0
        cohort['refund_vnd'] += state.customer_refund_gross_vnd
        days.add(order_day)
        payment, captures = primary_capture(ix, order.key)
        partner, method = _capture_rail(captures or ([payment] if payment else []))
        segment = groups[state.channel_code or "unknown", partner or "unknown", method or "unknown"]
        segment.orders += 1
        actual = diag.actuals[order.key]
        payout_eligible = _ordinary_payout(order, state, actual)
        segment.transit += state.transit_vnd
        segment.captures += payout_eligible
        week = segment.trend[_week(order_day)]
        week["orders"] += 1
        cancelled = bool(order.get("cancelled_at")) or order.get("fulfillment_status") == "cancelled"
        gross = sum(row.get('amount_vnd') or 0 for row in captures) if len(captures) != 1 else (
            captures[0].get('amount_vnd') or 0)
        if captures and not cancelled:
            seller_basis = order.get("seller_basis_vnd")
            payable = order.get("customer_payable_vnd")
            if seller_basis is not None and payable and gross > 0:
                sales = round(seller_basis * min(gross, payable) / payable)
                cohort['sales_vnd'] += sales
                # Use exactly the same capped sale once, including mixed/unknown rails.
                daily_rails[order_day, method or 'unknown', partner or 'unknown'] += sales
                segment.sales += sales
                segment.sales_orders += 1
                week["sales_revenue_vnd"] += sales

        receipts, paid_days = _receipt_events(ix, actual, as_of)
        paid_day = _payout_day(receipts, state, actual) if payout_eligible else None
        if payout_eligible:
            segment.ordinary_count += 1
            segment.ordinary_paid += gross
            segment.ordinary_fee -= state.expected.components["payment_fee"]
            segment.assumed_rails += state.expected.rail_basis == "domestic_fallback"
        segment.matched += bool(payout_eligible and paid_day)
        segment.partial_receipt_orders += bool(payout_eligible and paid_days and paid_day is None)
        segment.captured_value += gross if payout_eligible else 0
        segment.matched_value += gross if payout_eligible and paid_day else 0
        if receipts and state.attributed_receipt_vnd is not None:
            segment.receipt_orders += 1
            if paid_day is not None:
                segment.eligible_receipt_orders += 1
                segment.eligible_receipts += sum(receipts.values())
            for day, amount in receipts.items():
                days.add(day)
                segment.receipts += amount
                segment.trend[_week(day)]["receipts_vnd"] += amount
                daily[day, state.channel_code or 'unknown']['received_vnd'] += amount
        start = (clock_time(order, payment)[0] if payment else None) or order_time
        base = clock_day(policy, payment, state.expected, start)
        due = state.expected.expected_payout_date
        fee_before, base_before = segment.fee, segment.fee_base
        _observe_deductions(segment, ix, actual, method, as_of, state.expected.components)
        cohort['fee_vnd'] += segment.fee - fee_before
        cohort['fee_base_vnd'] += segment.fee_base - base_before
        if payout_eligible and due:
            segment.sla_days.append(policy.calendar.business_days_between(base, due))
            # Grace delays recovery only. Every matured payout remains in the SLA denominator.
            if due <= as_of:
                segment.with_sla += 1
                segment.on_time += paid_day is not None and paid_day <= due
        if paid_day is not None and paid_day >= start.date():
            segment.elapsed_business.append(max(0, policy.calendar.business_days_between(base, paid_day)))
            segment.elapsed_calendar.append((paid_day - start.date()).days)

        exceptions = [findings[key] for key in state.finding_keys if findings[key].is_exception]
        segment.exceptions += bool(exceptions)
        week["exception_orders"] += bool(exceptions)
        if state.open_exposure_vnd is not None:
            segment.known_exposure += 1
            segment.exposure += state.open_exposure_vnd
            band = (_age_band(policy.calendar, state.expected.due_with_grace, as_of)
                    if state.money_state == "short" and due else "unknown")
            if any((finding.exposure_vnd or 0) > 0 for finding in exceptions):
                segment.ageing_counts[band] += 1
            for finding in exceptions:
                amount = finding.exposure_vnd or 0
                segment.shortfall += max(amount, 0)
                segment.excess += max(-amount, 0)
                bucket = band if amount > 0 else "unknown"
                segment.ageing[bucket] += amount
                segment.shortfall_ageing[bucket] += max(amount, 0)
                segment.excess_ageing[bucket] += max(-amount, 0)

    non_sales: dict[str, dict[str, int]] = defaultdict(lambda: dict(count=0, amount_vnd=0))
    for key, classification in ix.bank_class.items():
        day = ix.bank_lines[key].get("booking_date")
        if day is None or day > as_of or classification.amount_vnd <= 0:
            continue
        if classification.label == "customer_transfer" and key not in ix.bank_order:
            label = "unidentified_credit"
        elif not classification.is_sales:
            label = classification.label
        else:
            continue
        non_sales[label]["count"] += 1
        non_sales[label]["amount_vnd"] += classification.amount_vnd
        daily[day, 'unknown']['non_sales_vnd'] += classification.amount_vnd

    start, end = (min(days), max(days)) if days else (None, None)
    window_days = (end - start).days + 1 if start and end else 0
    return dict(daily=[dict(day=day.isoformat(), channel=channel, **amounts)
                       for (day, channel), amounts in sorted(daily.items())],
                daily_rails=[dict(day=day.isoformat(), method=method, partner=partner, sales_vnd=amount)
                             for (day, method, partner), amount in sorted(daily_rails.items())],
                window=dict(start=start.isoformat() if start else None, end=end.isoformat() if end else None,
                            calendar_days=window_days), non_sales_credits=dict(sorted(non_sales.items())),
                segments=[dict(channel=channel, partner=partner, method=method, **segment.payload(window_days))
                          for (channel, partner, method), segment in sorted(groups.items())])
