"""Structured features projected from C02 cases and source refs."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from backend.contracts.cases import BOOKS_CODES, case_order_ids, case_refs
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.matching import CAPTURE_OK
from backend.financial_intelligence.model import FinancialStateRelease


def case_subject(ctx: EvaluationContext, release: FinancialStateRelease, case_key: str) -> dict[str, str]:
    """Bind a search to one release. A grouped case inherits only shared, known dimensions."""
    mid = ctx.merchant_id
    if (mid != release.merchant_id or mid != ctx.policy.merchant_id or ctx.as_of.isoformat() != release.as_of
            or release.input_versions.get("policy_id") != ctx.policy.policy_id
            or release.input_versions.get("snapshot_digest") != ctx.snapshot.snapshot_digest):
        return {}
    case = next((row for row in case_refs(release, ctx) if row.case_key == case_key), None)
    if not case:
        return {}
    subject = {"code": case.primary_code}
    if case.first_divergence_step:
        subject["step"] = case.first_divergence_step
    ids = set(case_order_ids(case, release))
    terms = {term.contract_id: term for term in ctx.policy.contracts if term.merchant_id == mid}
    orders = [row for row in release.orders if row.order_id in ids and row.merchant_id == mid]
    if not orders or len(orders) != len(ids):
        return {**subject, "case_key": case_key}
    contracts = [terms.get(row.expected.contract_id) for row in orders]
    dimensions = {
        "channel": {row.channel_code for row in orders},
        "partner": {term.provider_code if term else None for term in contracts},
        "method": {term.method_code if term else None for term in contracts},
        "rail": {row.expected.rail_code if row.expected.rail_basis in {"single_rail", "fee_match"} else None
                 for row in orders},
    }
    for name, values in dimensions.items():
        if len(values) == 1 and (value := next(iter(values))):
            subject[name] = value
    stores = {row.get("store_id") for row in ctx.snapshot.records("sales_orders")
              if row.merchant_id == mid and row.key in ids}
    if len(stores) == 1 and (store_id := next(iter(stores))):
        subject["store_id"] = store_id
    if "partner" not in subject or "channel" not in subject or len(stores) > 1:
        # Never turn a note on an ambiguous or mixed case into a shop-wide rule.
        subject["case_key"] = case_key
    return subject


@dataclass(frozen=True)
class CaseObservation:
    case_key: str
    order_id: str | None
    day: str
    code: str
    partner: str | None
    channel: str | None
    step: str | None
    owner: str | None
    payout_day: int | None
    amount_vnd: int | None
    customer_money: bool
    source_refs: list[str]
    is_exception: bool = True
    store_id: str | None = None
    method: str | None = None
    rail: str | None = None
    batch_ids: tuple[str, ...] = ()
    impact_amounts: tuple[tuple[str, int], ...] = ()

    @property
    def subject(self) -> dict[str, str | None]:
        dimensions = {"store_id": self.store_id, "method": self.method, "rail": self.rail}
        return {"code": self.code, "partner": self.partner, "channel": self.channel, "step": self.step,
                **{name: value for name, value in dimensions.items() if value}}


def observations(ctx: EvaluationContext, release: FinancialStateRelease) -> list[CaseObservation]:
    """Project one row per case/finding mechanism without re-valuing any finding."""
    orders = {row.key: row for row in ctx.snapshot.records("sales_orders")}
    states = {state.order_id: state for state in release.orders}
    findings = {finding.finding_key: finding for finding in release.findings}
    obligations = {item.obligation_id: item for item in release.obligations}
    contracts = {term.contract_id: term for term in ctx.policy.contracts if term.merchant_id == ctx.merchant_id}
    payments = {row.key: row for row in ctx.snapshot.records("payments")}
    banks = {row.key: row for row in ctx.snapshot.records("bank_statement")}
    batches = {f"settlement_lines:{row.key}": row.get("settlement_id")
               for row in ctx.snapshot.records("settlement_lines") if row.merchant_id == ctx.merchant_id}
    batches.update({f"settlements:{row.key}": row.key for row in ctx.snapshot.records("settlements")
                    if row.merchant_id == ctx.merchant_id})
    impacts = {item.impact_key: abs(item.amount_vnd) for item in release.impact_items
               if item.merchant_id == ctx.merchant_id and item.certainty == "record_backed"}
    partners: dict[str, set[str]] = defaultdict(set)
    capture_times = defaultdict(list)
    for link in release.links:
        if link.relation == "payment->order" and link.status == "confirmed" and link.source.key in payments:
            provider = payments[link.source.key].get("provider_code")
            if provider:
                partners[link.target.key].add(provider)
            payment = payments[link.source.key]
            if payment.get("status") in CAPTURE_OK:
                capture_times[link.target.key].append(payment.get("completed_at") or payment.get("initiated_at"))
    result = []
    for case in case_refs(release, ctx):
        matches = [findings[key] for key in case.finding_keys]
        by_scope_code = defaultdict(list)
        for finding in matches:
            if finding.code in BOOKS_CODES and case.primary_code not in BOOKS_CODES:
                continue
            if finding.is_exception or finding.code == case.primary_code:
                by_scope_code[finding.scope_id, finding.code].append(finding)
        for (scope_id, _), group in sorted(by_scope_code.items()):
            primary = group[0]
            order, state = orders.get(scope_id), states.get(scope_id)
            linked = [obligations[key] for item in group for key in item.obligation_ids]
            term = contracts.get(state.expected.contract_id) if state else None
            candidates = partners[scope_id]
            partner = term.provider_code if term else next(iter(candidates)) if len(candidates) == 1 else None
            if partner is None:
                counterparties = {item.counterparty for item in linked if item.kind == "collect_from_partner"}
                partner = next(iter(counterparties)) if len(counterparties) == 1 else None
            day = order.get("order_time").date() if order else primary.details.get("business_date")
            if not day and primary.scope_type == "bank_line" and scope_id in banks:
                day = banks[scope_id].get("booking_date")
            if not day:
                continue
            due = state.expected.expected_payout_date if state else None
            captures = [value for value in capture_times[scope_id] if value is not None]
            start = min(captures) if captures else order.get("order_time") if order else None
            payout_day = None
            if due and start is not None and isinstance(day, date):
                base = ctx.policy.calendar.base_day(start, term.cutoff_hour if term else 24)
                payout_day = max(0, ctx.policy.calendar.business_days_between(base, min(ctx.as_of_date, due)))
            responsible = {item.counterparty for item in linked if item.kind == "collect_from_partner"}
            owner = next(iter(responsible)) if len(responsible) == 1 else primary.default_owner
            result.append(CaseObservation(
                case.case_key, scope_id if order else None, day.isoformat(), primary.code, partner,
                state.channel_code if state else None, case.first_divergence_step or primary.loss_stage,
                owner, payout_day, case.amount_at_stake_vnd, case.customer_money,
                [f"finding:{item.finding_key}@{item.version}" for item in group], primary.is_exception,
                store_id=order.get("store_id") if order else None, method=term.method_code if term else None,
                rail=state.expected.rail_code if state and state.expected.rail_basis in {"single_rail", "fee_match"} else None,
                batch_ids=tuple(sorted({batches[ref] for item in group for ref in item.evidence if batches.get(ref)})),
                impact_amounts=tuple(sorted({(key, impacts[key]) for item in group
                                            for key in item.impact_keys if key in impacts})),
            ))
    return result
