"""Allowlisted merchant profile and effective C12 terms."""
from collections import defaultdict
from datetime import datetime

from backend.common.canonical import digest, to_plain
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease
from backend.policy_catalog import ContractTerm


def contract_source(term: ContractTerm) -> str:
    return f"merchant_provider_contracts:{term.contract_id}"


def active_contracts(ctx: EvaluationContext, as_of: datetime) -> list[ContractTerm]:
    return sorted((term for term in ctx.policy.contracts if term.merchant_id == ctx.merchant_id
                   and term.effective_on(as_of.date())), key=lambda term: term.contract_id)


def build_profile(ctx: EvaluationContext, release: FinancialStateRelease, as_of: datetime) -> dict:
    """Use explicit field allowlists; account numbers are never stored unmasked."""
    merchant = next((row for row in ctx.snapshot.records("merchants") if row.merchant_id == ctx.merchant_id), None)
    accounts = []
    for row in sorted(ctx.snapshot.records("bank_accounts"), key=lambda item: item.key):
        if row.merchant_id != ctx.merchant_id or (row.get("opening_date") and row.get("opening_date") > as_of.date()):
            continue
        number = row.get("account_no") or ""
        accounts.append({"bank": row.get("bank_name"), "currency": row.get("currency"),
                         "masked_number": "****" + (number[-4:] if len(number) > 4 else ""),
                         "source_ref": f"bank_accounts:{row.ref.artifact_sha256}#{row.ref.locator}"})
    summary: dict[str, dict[str, int]] = defaultdict(lambda: {"orders": 0, "observed_receipt_vnd": 0})
    for order in release.orders:
        summary[order.channel_code]["orders"] += 1
        summary[order.channel_code]["observed_receipt_vnd"] += order.attributed_receipt_vnd or 0
    terms = active_contracts(ctx, as_of)
    partner_channels: dict[str, set[str]] = defaultdict(set)
    providers_by_contract = {term.contract_id: term.provider_code for term in ctx.policy.contracts
                             if term.merchant_id == ctx.merchant_id}
    for order in release.orders:
        partner = providers_by_contract.get(order.expected.contract_id)
        if partner:
            partner_channels[partner].add(order.channel_code)
    payments = {row.key: row for row in ctx.snapshot.records("payments") if row.merchant_id == ctx.merchant_id}
    channels = {row.order_id: row.channel_code for row in release.orders}
    for link in release.links:
        if (link.relation == "payment->order" and link.status == "confirmed"
                and link.source.key in payments and link.target.key in channels):
            provider = payments[link.source.key].get("provider_code")
            if provider:
                partner_channels[provider].add(channels[link.target.key])
    raw_type = merchant.get("business_type") if merchant else None
    return {
        "merchant_id": ctx.merchant_id, "as_of": as_of.isoformat(), "policy_version": ctx.policy.policy_id,
        "name": (merchant.get("trade_name") or merchant.get("legal_name")) if merchant else None,
        "business_type": raw_type.lower() if raw_type and raw_type.lower() in {"household", "company"} else None,
        "source_refs": [merchant.ref.short()] if merchant else [],
        "channels": sorted(summary), "channel_summary": dict(sorted(summary.items())), "bank_accounts": accounts,
        "partners": sorted(set(partner_channels) | {term.provider_code for term in terms}),
        "active_contracts": [dict(to_plain(term), source_ref=contract_source(term),
                                  channels=sorted(partner_channels[term.provider_code])) for term in terms],
        "context_ref": None,
    }


def policy_dependencies(ctx: EvaluationContext, as_of: datetime) -> dict[str, dict]:
    """Fingerprint material terms to invalidate only affected subjects."""
    groups: dict[tuple[str, str, str], list[ContractTerm]] = defaultdict(list)
    for term in active_contracts(ctx, as_of):
        groups[term.provider_code, term.method_code, term.rail_code].append(term)
    return {
        digest([partner, method, rail]): {"digest": digest([terms, ctx.policy.sla.get((partner, method))]),
                                       "subject": {"partner": partner, "method": method, "rail": rail}}
        for (partner, method, rail), terms in sorted(groups.items())
    }
