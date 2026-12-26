"""Builds the pinned ``PolicySnapshot`` of C12 from the reference tables of a merchant.

This package resolves which contract, fee and calendar applies on a date, and in which order of precedence.
The core engine (C02) then chooses the payment rail and computes the money.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from backend.common.fee_terms import instant, replaced_ids
from backend.common.money import processing_fee

from backend.data_integration.models import NormalizedDataSnapshot, Record
from backend.common.calendar import BusinessCalendar
from backend.common.canonical import digest


@dataclass(frozen=True)
class ContractTerm:
    contract_id: str
    merchant_id: str
    rail_code: str
    provider_code: str
    method_code: str
    effective_from: date
    effective_to: date | None
    percent_bps: int
    fixed_fee_vnd: int
    commission_bps: int
    payment_fee_bps: int
    withholding_bps: int
    sla_business_days: int
    cutoff_hour: int

    min_vnd: int | None = None
    max_vnd: int | None = None
    received_at: str | None = None
    supersedes: str | None = None

    def __post_init__(self):
        processing_fee(0, self.percent_bps, self.fixed_fee_vnd, self.min_vnd, self.max_vnd)
        if self.received_at is not None:
            instant(self.received_at)

    def effective_on(self, d: date) -> bool:
        return self.effective_from <= d and (self.effective_to is None or d <= self.effective_to)


@dataclass(frozen=True)
class SlaTerm:
    provider_code: str
    method_code: str
    sla_business_days: int
    cutoff_hour: int
    grace_business_days: int


@dataclass(frozen=True)
class RootCause:
    code: str
    is_exception: bool
    loss_stage: str
    default_owner: str | None
    name_vi: str
    default_action_vi: str


@dataclass(frozen=True)
class Resolution:
    status: str                      # resolved | not_found | expired | not_effective | conflict
    candidates: tuple[ContractTerm, ...]
    reason: str = ""
    nearest: tuple[ContractTerm, ...] = ()       # closest version outside the date, for explanation only


@dataclass(frozen=True)
class PolicySnapshot:
    policy_id: str
    merchant_id: str
    contracts: tuple[ContractTerm, ...]
    sla: dict[tuple[str, str], SlaTerm]
    root_causes: dict[str, RootCause]
    calendar: BusinessCalendar
    domestic_rail_codes: frozenset[str]          # rail used as Appendix A domestic fallback
    evaluation_cutoff: str                       # ISO instant, Appendix A reference cut-off
    cod_sla_business_days: int = 7               # Appendix A: COD 7 business days from order time
    params: dict = field(default_factory=dict)

    known_at: datetime | None = None

    def visible_contracts(self, known_at=None):
        cutoff = self.known_at if known_at is None else instant(known_at)
        if cutoff is None:
            return self.contracts
        return tuple(c for c in self.contracts if c.received_at is None or instant(c.received_at) <= cutoff)

    def resolve(self, merchant_id: str, provider: str, method: str, on: date,
                known_at: datetime | str | None = None) -> Resolution:
        """Effective contract rows; several rails are candidates, same rail twice is a conflict.

        A version outside the date is named but never a candidate, however recent it is.
        """
        route = tuple(c for c in self.visible_contracts(known_at) if c.merchant_id == merchant_id and c.provider_code == provider
                      and c.method_code == method)
        cands = tuple(c for c in route if c.effective_on(on))
        if not cands:
            reason = f"no effective contract for {provider}/{method} on {on}"
            if ended := [c for c in route if c.effective_to and c.effective_to < on]:
                last = max(c.effective_to for c in ended)
                return Resolution("expired", (), reason, tuple(c for c in ended if c.effective_to == last))
            if future := [c for c in route if c.effective_from > on]:
                first = min(c.effective_from for c in future)
                return Resolution("not_effective", (), reason, tuple(c for c in future if c.effective_from == first))
            return Resolution("not_found", (), reason)
        if any(c.supersedes is not None for c in cands):
            links = {c.contract_id: (c.rail_code, c.received_at, c.supersedes) for c in route}
            if len(links) != len(route):
                return Resolution("conflict", cands, "duplicate contract IDs")
            try:
                replaced = replaced_ids(links, {c.contract_id for c in cands})
            except ValueError as exc:
                return Resolution("conflict", cands, str(exc))
            cands = tuple(c for c in cands if c.contract_id not in replaced)
        rails = [c.rail_code for c in cands]
        if len(rails) != len(set(rails)):
            return Resolution("conflict", cands, "overlapping effective rows for the same rail")
        return Resolution("resolved", cands)

    def versions_of_rail(self, merchant_id: str, provider: str, method: str, rail: str) -> tuple[ContractTerm, ...]:
        return tuple(c for c in self.visible_contracts() if c.merchant_id == merchant_id and c.provider_code == provider
                     and c.method_code == method and c.rail_code == rail)

    def grace(self, provider: str, method: str) -> int | None:
        t = self.sla.get((provider, method))
        return t.grace_business_days if t else None


def _term(r: Record) -> ContractTerm:
    f = r.fields
    received = f.get("received_at")
    if any(f.get(k) is not None for k in ("min_vnd", "max_vnd", "supersedes")) and f["percent_bps"] is None:
        raise ValueError("missing percentage on an extended fee term")
    return ContractTerm(f["contract_id"], f["merchant_id"], f["rail_code"], f["provider_code"], f["method_code"],
                        f["effective_from"], f["effective_to"], f["percent_bps"] or 0, f["fixed_fee_vnd"] or 0,
                        f["commission_bps"] or 0, f["payment_fee_bps"] or 0, f["withholding_bps"] or 0,
                        f["sla_business_days"], f["cutoff_hour"], f.get("min_vnd"), f.get("max_vnd"),
                        instant(received).isoformat() if received is not None else None, f.get("supersedes"))


SANDBOX_HOLIDAYS = frozenset({date(2026, 9, 2)})   # [BTC] Appendix A


def build_policy(snapshot: NormalizedDataSnapshot, holidays: frozenset[date] = SANDBOX_HOLIDAYS,
                 domestic_rail_codes: frozenset[str] = frozenset({"CARD_DOM"}),
                 evaluation_cutoff: str = "2026-12-02T23:59:59+07:00") -> PolicySnapshot:
    ref = snapshot.reference_inputs
    contracts = tuple(sorted((_term(r) for r in ref.get("merchant_provider_contracts", ())
                              if r.merchant_id == snapshot.merchant_id), key=lambda c: c.contract_id))
    sla = {}
    for r in ref.get("sla_policies", ()):
        f = r.fields
        sla[(f["provider_code"], f["method_code"])] = SlaTerm(f["provider_code"], f["method_code"],
                                                              f["sla_business_days"], f["cutoff_hour_local"],
                                                              f["grace_business_days"])
    rcs = {}
    for r in ref.get("root_causes", ()):
        f = r.fields
        rcs[f["root_cause_code"]] = RootCause(f["root_cause_code"], bool(f["is_exception"]), f["loss_stage"],
                                              f["default_owner"], f["name_vi"] or "", f["default_action_vi"] or "")
    cal = BusinessCalendar(holidays)
    # Digest only present extension fields, preserving the exact shape of historical terms.
    extended = {"min_vnd", "max_vnd", "received_at", "supersedes"}
    pinned = [{k: v for k, v in vars(c).items() if v is not None or k not in extended} for c in contracts]
    pid = digest({"contracts": pinned, "sla": sorted(sla.values(), key=lambda s: (s.provider_code, s.method_code)),
                  "rc": sorted(rcs), "holidays": sorted(holidays), "dom": sorted(domestic_rail_codes),
                  "cutoff": evaluation_cutoff})
    return PolicySnapshot("POL-" + pid[:16], snapshot.merchant_id, contracts, sla, rcs, cal,
                          frozenset(domestic_rail_codes), evaluation_cutoff)
