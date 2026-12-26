"""EvaluationContext, engine config and the Input Requirement Matrix (feedback 3.1).

C01 reports *input state* (coverage per collection). C02 owns the decision of
which conclusions that state allows. A conclusion that relies on the **absence**
of a record (e.g. "payout not received") needs complete coverage of the
collection over the relevant window; positive evidence only needs usable rows.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime

from backend.data_integration.models import CoverageStatus, NormalizedDataSnapshot
from backend.policy_catalog import PolicySnapshot

from .model import RunMode

ENGINE_VERSION = "c02-core-0.5.0"


@dataclass(frozen=True)
class EngineConfig:
    gateway_ref_precedence: bool = True          # [DATA] reconciliation-rules: gateway order ref wins
    transfer_window_days: int = 5                # calendar days after initiation for a direct credit
    named_transfers: bool = True                 # match credits whose text writes out the order codes
    surplus_note_vnd: int = 50_000               # a surplus within both limits waits on its own and asks nobody
    surplus_note_percent: int = 10
    # [DATA] vocabulary of the sandbox source profile (configuration, not rules about specific records)
    oms_collected_statuses: tuple[str, ...] = ("paid", "cod_collected")   # OMS claims the money was collected
    fulfilled_statuses: tuple[str, ...] = ("delivered",)
    cancelled_statuses: tuple[str, ...] = ("cancelled",)
    self_custody_methods: tuple[str, ...] = ("CASH",)                     # money stays in the store, no payout
    carrier_methods: tuple[str, ...] = ("COD",)                           # carrier collects and remits
    primary_label_priority: tuple[str, ...] = (
        "CANCEL_NOT_REFUNDED", "DUPLICATE_CAPTURE", "CHARGEBACK", "FALSE_PAYMENT_SUCCESS", "COD_NOT_REMITTED",
        "PROVIDER_HOLD", "SETTLEMENT_LATE", "FEE_OVERCHARGE", "SHIPPING_OMITTED", "PAYOUT_NETTING",
        "PARTIAL_PAYMENT", "ORDER_MAPPING_ERROR", "TRANSFER_UNMATCHED", "CASH_DRAWER_SHORT", "ENG_UNEXPLAINED_RESIDUAL",
        "ENG_COVERAGE_UNKNOWN", "ENG_AMBIGUOUS_MATCH", "REFUND_NOT_SYNCED", "STALE_FEE_SCHEDULE", "FEE_NOT_ACCRUED",
        "COMMISSION_NOT_ACCRUED", "WITHHOLDING_NOT_ACCRUED", "PLATFORM_SUBSIDY_MISSING", "ENG_BOOKS_MISMATCH",
        "ENG_UNPAID_NO_CAPTURE", "IN_TRANSIT", "NONE",
    )

    def as_dict(self) -> dict:
        return {"gateway_ref_precedence": self.gateway_ref_precedence,
                "transfer_window_days": self.transfer_window_days,
                "named_transfers": self.named_transfers,
                "surplus_note_vnd": self.surplus_note_vnd,
                "surplus_note_percent": self.surplus_note_percent,
                "oms_collected_statuses": list(self.oms_collected_statuses),
                "fulfilled_statuses": list(self.fulfilled_statuses),
                "cancelled_statuses": list(self.cancelled_statuses),
                "self_custody_methods": list(self.self_custody_methods),
                "carrier_methods": list(self.carrier_methods),
                "primary_label_priority": list(self.primary_label_priority)}


@dataclass(frozen=True)
class EvaluationContext:
    snapshot: NormalizedDataSnapshot
    policy: PolicySnapshot
    as_of: datetime
    run_mode: RunMode = RunMode.CURRENT
    engine_config: EngineConfig = field(default_factory=EngineConfig)
    engine_version: str = ENGINE_VERSION
    previous_release: object | None = None
    verification_inputs: tuple = ()
    outcome_evidence_inputs: tuple = ()
    governance_decisions: tuple = ()

    def __post_init__(self):
        # Replacing the context's time also re-pins term visibility for historical replay.
        if any(t.received_at is not None for t in self.policy.contracts):
            object.__setattr__(self, 'policy', replace(self.policy, known_at=self.as_of))

    @property
    def merchant_id(self) -> str:
        return self.snapshot.merchant_id

    @property
    def as_of_date(self) -> date:
        return self.as_of.date()


# ---------------------------------------------------------------------------- Input Requirement Matrix
# capability -> (collections needing usable positive evidence, collections needing COMPLETE coverage to the as_of)
REQUIREMENTS: dict[str, tuple[tuple[str, ...], tuple[str, ...], str]] = {
    "forecast": (("sales_orders", "payments"), (), "contractual net and payout date per order"),
    "capture_absence": (("payments",), ("payments",), "conclude that no successful capture exists"),
    "payout_absence": (("settlements", "settlement_lines", "bank_statement"),
                       ("settlements", "settlement_lines", "bank_statement"),
                       "conclude a payout is missing or overdue"),
    "cod_remittance": (("cod_shipments",), ("cod_shipments", "settlements", "settlement_lines", "bank_statement"),
                       "conclude COD money is not remitted"),
    "settlement_components": (("settlement_lines",), (), "compare fees and components on received payouts"),
    "bank_receipt": (("bank_statement",), (), "use bank credits/debits as positive evidence"),
    "bank_absence": (("bank_statement",), ("bank_statement",), "conclude money did not reach the bank"),
    "refund_absence": (("refunds",), ("refunds",), "conclude a customer was not refunded"),
    "books": (("ar_subledger",), (), "compare books with settlement components"),
    "cash_drawer": (("cash_drawer_daily",), ("cash_drawer_daily",), "cash counted vs POS cash"),
}


@dataclass(frozen=True)
class CapabilityStatus:
    name: str
    available: bool
    reasons: tuple[str, ...]


def assess_capabilities(snapshot: NormalizedDataSnapshot, as_of: date) -> dict[str, CapabilityStatus]:
    out: dict[str, CapabilityStatus] = {}
    for name, (positive, complete, _) in REQUIREMENTS.items():
        reasons: list[str] = []
        for coll in positive:
            cov = snapshot.coverage.get(coll)
            if cov is None or not (cov.rows_accepted > 0 or cov.status in (CoverageStatus.COMPLETE,
                                                                          CoverageStatus.NOT_APPLICABLE)):
                reasons.append(f"{coll}:no_usable_rows")
        for coll in complete:
            cov = snapshot.coverage.get(coll)
            if cov is None:
                reasons.append(f"{coll}:not_registered")
            elif cov.status is CoverageStatus.NOT_APPLICABLE:
                continue
            elif cov.status is not CoverageStatus.COMPLETE:
                reasons.append(f"{coll}:{cov.status.value}")
            elif cov.usable_window is None or cov.usable_window.end < as_of:
                reasons.append(f"{coll}:window_ends_before_as_of")
        out[name] = CapabilityStatus(name, not reasons, tuple(reasons))
    return out
