"""S02 Forecast: contractual net and expected payout date (Case Appendix A, C02 §4 S02).

Fee rounding: each fee component is rounded on its own with ``bps_fee`` and the
results are added (percent fee, fixed fee, marketplace payment fee, commission,
withholding). Verified against the 50-row practice set.
"""
from __future__ import annotations

from datetime import date, timedelta

from backend.common.money import bps_fee, processing_fee
from backend.data_integration.models import Record
from backend.policy_catalog import ContractTerm, PolicySnapshot

from .customer_balance import capture_parts
from .matching import CAPTURE_OK, MatchIndex
from .model import ExpectedFacts


def expected_components(order: Record, c: ContractTerm, paid: int) -> dict[str, int]:
    """Expected settlement components, signed from the merchant's view."""
    sb = order.get("seller_basis_vnd") or 0
    processing = processing_fee(paid, c.percent_bps, c.fixed_fee_vnd, c.min_vnd, c.max_vnd)
    processing += bps_fee(paid, c.payment_fee_bps)
    return {
        "sale": sb + (order.get("shipping_customer_vnd") or 0),
        "platform_subsidy": order.get("discount_platform_vnd") or 0,
        "payment_fee": -processing,
        "commission": -bps_fee(sb, c.commission_bps),
        "withholding": -bps_fee(sb, c.withholding_bps),
        "shipping_fee": -(order.get("shipping_merchant_vnd") or 0),
    }


def observed_fee(ix: MatchIndex, pay: Record) -> int | None:
    lines = [l for l in ix.lines_by_payment.get(pay.key, ()) if l.get("line_type") == "payment_fee"]
    if lines:
        return -sum(l.get("amount_vnd") for l in lines)
    return pay.get("fee_vnd")


def clock_time(order: Record, pay: Record):
    if pay.get("method_code") == "COD":
        return order.get("order_time"), "order_time"
    if pay.get("completed_at"):
        return pay.get("completed_at"), "completed_at"
    return pay.get("initiated_at"), "initiated_at"


def payout_dates(policy: PolicySnapshot, pay: Record, c: ContractTerm, t) -> tuple[date, date | None]:
    cal = policy.calendar
    sla = policy.cod_sla_business_days if pay.get("method_code") == "COD" else c.sla_business_days
    expected = cal.add_business_days(cal.base_day(t, c.cutoff_hour), sla)
    grace = policy.grace(pay.get("provider_code"), pay.get("method_code"))
    return expected, (cal.add_business_days(expected, grace) if grace is not None else None)

def clock_day(policy: PolicySnapshot, pay: Record | None, facts: ExpectedFacts, t) -> date:
    """Day the payout clock starts: the same cutoff and calendar that set the expected payout date (R03)."""
    term = next((c for c in policy.contracts if c.contract_id == facts.contract_id), None)
    sla = policy.sla.get((pay.get("provider_code"), pay.get("method_code"))) if pay else None
    return policy.calendar.base_day(t, term.cutoff_hour if term else sla.cutoff_hour if sla else 24)


def first_overdue_date(grace_end: date) -> date:
    return grace_end + timedelta(days=1)


def practice_net(facts: ExpectedFacts) -> int | None:
    """The practice CSV leaves unresolved card nets blank. Appendix A prices them domestically."""
    return None if facts.rail_basis == "domestic_fallback" else facts.contractual_net_vnd


def primary_capture(ix: MatchIndex, order_id: str) -> tuple[Record | None, list[Record]]:
    caps = ix.captures(order_id)
    ok = [p for p in caps if p.get("status") in CAPTURE_OK]
    if ok:
        return ok[0], ok
    return (caps[0] if caps else None), []


def forecast_order(ix: MatchIndex, policy: PolicySnapshot, order: Record) -> ExpectedFacts:
    pay, ok = primary_capture(ix, order.key)
    if pay is None:
        return ExpectedFacts(order.key, False, "none", "no payment linked to the order")
    payable = order.get("customer_payable_vnd")
    if (len(ok) > 1 and type(payable) is int and payable > 0
            and all(type(p.get("amount_vnd")) is int and p.get("amount_vnd") > 0 for p in ok)):
        tenders = [p for p, applied, _ in capture_parts(ok, payable) if applied]
        if len(tenders) > 1:
            return _split_forecast(ix, policy, order, tenders)
    return _forecast_capture(ix, policy, order, pay)


def charge_terms(ix: MatchIndex, policy: PolicySnapshot, order: Record) -> dict[str, dict]:
    """Inspect each successful charge, including excess, without inflating the invoice forecast."""
    terms = {}
    for pay in ix.captures(order.key):
        if pay.get('status') not in CAPTURE_OK or type(pay.get('amount_vnd')) is not int:
            continue
        leg = _forecast_capture(ix, policy, order, pay)
        fee = -leg.components['payment_fee'] if leg.components else None
        terms[pay.key] = dict(contract_id=leg.contract_id, contractual_fee_vnd=fee,
                              fee_assumed=leg.rail_basis == 'domestic_fallback',
                              settlement_lines=sorted(row.key for row in ix.lines_by_payment.get(pay.key, ())))
    return terms


def charge_forecasts(ix: MatchIndex, policy: PolicySnapshot, order: Record, pays: list[Record]) -> dict[str, ExpectedFacts] | None:
    """Terms and due date of each charge on its own. None when one of them has no resolved contract."""
    legs = {pay.key: _forecast_capture(ix, policy, order, pay) for pay in pays}
    return legs if all(leg.components is not None for leg in legs.values()) else None


def _split_forecast(ix: MatchIndex, policy: PolicySnapshot, order: Record, tenders: list[Record]) -> ExpectedFacts:
    """Price processing per transaction. Invoice-level amounts are recognized once."""
    legs = [_forecast_capture(ix, policy, order, pay) for pay in tenders]
    base = legs[0]
    if any(leg.components is None for leg in legs):
        return ExpectedFacts(order.key, False, base.capture_basis, "unresolved split payment contract")
    if any(leg.components[k] != base.components[k] for leg in legs for k in ("commission", "withholding")):
        return ExpectedFacts(order.key, False, base.capture_basis, "incompatible invoice terms across split payments")
    base.capture_schedule = tuple(dict(payment_id=pay.key, contract_id=leg.contract_id, rail_code=leg.rail_code,
                                       rail_basis=leg.rail_basis,
                                       paid_amount_vnd=leg.paid_amount_vnd, payment_fee_vnd=-leg.components["payment_fee"],
                                       expected_payout_date=leg.expected_payout_date, due_with_grace=leg.due_with_grace)
                                  for pay, leg in zip(tenders, legs))
    base.paid_amount_vnd = sum(leg.paid_amount_vnd for leg in legs)
    base.components["payment_fee"] = sum(leg.components["payment_fee"] for leg in legs)
    base.investigation_net_vnd = sum(base.components.values())
    base.contractual_net_vnd = (base.investigation_net_vnd
                                if all(leg.contractual_net_vnd is not None for leg in legs) else None)
    base.expected_payout_date = max(leg.expected_payout_date for leg in legs)
    base.due_with_grace = max(leg.due_with_grace for leg in legs) if all(leg.due_with_grace for leg in legs) else None
    base.assumptions = tuple(a for leg in legs for a in leg.assumptions)
    if len({leg.contract_id for leg in legs}) > 1:
        base.contract_id = base.rail_code = None
        base.rail_basis = "split"
    if any(leg.rail_basis == "domestic_fallback" for leg in legs[1:]) or base.assumptions:
        base.rail_basis = "domestic_fallback"
    return base


def _forecast_capture(ix: MatchIndex, policy: PolicySnapshot, order: Record, pay: Record) -> ExpectedFacts:
    status = pay.get("status")
    t, t_basis = clock_time(order, pay)
    if not t:
        return ExpectedFacts(order.key, False, "none", "missing capture time")
    res = policy.resolve(ix.merchant_id, pay.get("provider_code"), pay.get("method_code"), t.date())
    eligible = status in CAPTURE_OK
    basis = {"success": "success", "collected_by_carrier": "carrier_collected"}.get(status, "none")
    if res.status != "resolved":
        # Stored releases are keyed by engine version. Why no row applies belongs to the Policy Engine answer.
        outcome = "conflict" if res.status == "conflict" else "not_found"
        return ExpectedFacts(order.key, False, basis, f"contract {outcome}: {res.reason}",
                             paid_amount_vnd=pay.get("amount_vnd"))
    paid = pay.get("amount_vnd") or 0
    assumptions: list[str] = []
    if len(res.candidates) == 1:
        c, rail_basis = res.candidates[0], "single_rail"
    else:
        obs = observed_fee(ix, pay)
        def matched(fee):
            hits = [c for c in res.candidates if fee is not None
                    and -expected_components(order, c, paid)["payment_fee"] == fee]
            return hits[0] if len(hits) == 1 else None

        payout, payment = matched(obs), matched(pay.get("fee_vnd"))
        conflict = payout and payment and payout != payment
        if (payout or payment) and not conflict:
            c, rail_basis = payout or payment, "fee_match"
        else:
            dom = [c for c in res.candidates if c.rail_code in policy.domestic_rail_codes]
            if len(dom) != 1:
                return ExpectedFacts(order.key, False, basis, "no unique domestic contract", paid_amount_vnd=paid)
            c = dom[0]
            rail_basis = "domestic_fallback"
            reason = "Phí trên hai nguồn mâu thuẫn" if conflict else "Chưa xác định loại thẻ từ phí"
            assumptions.append(f"{reason}. Giả định thẻ nội địa ({c.rail_code}) theo Phụ lục A, cần xác minh trước khi đòi phí.")
    comps = expected_components(order, c, paid)
    net = sum(comps.values())
    expected, due = payout_dates(policy, pay, c, t)
    f = ExpectedFacts(order.key, eligible, basis, None, c.contract_id, c.rail_code, rail_basis, paid, comps,
                      None, net, None, due, None, tuple(assumptions), time_basis=t_basis)
    if eligible:
        f.contractual_net_vnd = net
        f.expected_payout_date = expected
    else:
        # held / partial / failed / pending: no Appendix-A forecast; keep an internal schedule for held money
        f.reason = f"capture status {status}: no successful capture"
        f.due_with_grace = due if status == "held" else None
        f.investigation_payout_date = expected if status == "held" else None
        if status != "held":
            f.investigation_net_vnd = net if status == "partial" else None
    return f
