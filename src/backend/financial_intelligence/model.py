"""C02 domain model (see docs/components/c02-financial-intelligence.md)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any


class RunMode(str, Enum):
    CURRENT = "current"          # evaluate present state; may become the active release
    REPLAY = "replay"            # reproduce a past evaluation from its pinned inputs; never re-publishes
    RESTATEMENT = "restatement"  # old period with later evidence; labelled, never auto-activates


class Dim(str, Enum):
    """ImpactItem dimensions (C02 §5.2). Never summed across dimensions."""

    SHORTFALL = "merchant_cash_shortfall"
    EXCESS = "merchant_cash_excess"
    CUSTOMER_REFUND = "customer_refund_gross"
    TRANSIT = "transit"
    UNAPPLIED = "unapplied"
    ALLOCATION = "allocation_correction"
    ACCOUNTING = "accounting_adjustment"
    CUSTOMER_DEBT = "customer_receivable"
    RESIDUAL = "unexplained_residual"


@dataclass(frozen=True)
class Ref:
    collection: str
    key: str

    def __str__(self) -> str:
        return f"{self.collection}:{self.key}"


@dataclass(frozen=True)
class Link:
    relation: str                 # payment->order, line->payment, line->order, settlement->bank, bank->order ...
    source: Ref
    target: Ref
    basis: str                    # exact key used, or candidate constraint basis
    rule_id: str
    status: str = "confirmed"     # confirmed | candidate | conflict


@dataclass(frozen=True)
class BankLineClass:
    statement_line: Ref
    label: str        # payout | bank_interest | bank_fee | owner_funding | provider_debit | customer_transfer | unclassified_credit | unclassified_debit
    basis: str
    rule_id: str
    amount_vnd: int
    is_sales: bool


@dataclass(frozen=True)
class Allocation:
    layer: str          # bank->settlement | settlement->order | settlement->period | bank->order | bank->unapplied
    source: Ref
    target: Ref | None
    amount_vnd: int     # signed
    rule_id: str


@dataclass
class ExpectedFacts:
    order_id: str
    eligible: bool
    capture_basis: str | None                  # success | carrier_collected | none
    reason: str | None                         # null reason when not eligible / not computable
    contract_id: str | None = None
    rail_code: str | None = None
    rail_basis: str | None = None              # single_rail | fee_match | domestic_fallback
    paid_amount_vnd: int | None = None
    components: dict[str, int] | None = None   # expected settlement components (signed, merchant view)
    contractual_net_vnd: int | None = None     # Appendix A forecast, including labelled domestic assumptions
    investigation_net_vnd: int | None = None   # internal valuation, not a promised payout
    expected_payout_date: date | None = None
    due_with_grace: date | None = None
    investigation_payout_date: date | None = None
    assumptions: tuple[str, ...] = ()
    time_basis: str | None = None              # completed_at | initiated_at | order_time
    capture_schedule: tuple[dict[str, Any], ...] = ()   # distinct split tenders only


@dataclass(frozen=True)
class ImpactItem:
    impact_key: str
    order_id: str | None
    merchant_id: str
    dimension: Dim
    amount_vnd: int
    basis: str                 # MoneyBasis.basis
    component: str
    refs: tuple[str, ...]
    certainty: str = "record_backed"   # record_backed | assumed | provisional


@dataclass
class Finding:
    finding_key: str
    version: str
    merchant_id: str
    scope_type: str            # order | merchant_day | bank_line | merchant
    scope_id: str
    code: str                  # catalogue code or engine code (prefixed ENG_ when not in catalogue)
    in_catalog: bool
    is_exception: bool
    loss_stage: str
    default_owner: str | None
    rule_id: str
    summary: str
    evidence: tuple[str, ...]
    impact_keys: tuple[str, ...]
    exposure_vnd: int | None   # contribution to sandbox open_exposure (+ short / - excess / 0 books-only)
    verification_status: str = "record_backed"
    assumptions: tuple[str, ...] = ()
    obligation_ids: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Obligation:
    obligation_id: str
    merchant_id: str
    kind: str
    counterparty: str
    amount_vnd: int | None
    basis: str
    finding_keys: tuple[str, ...]
    impact_keys: tuple[str, ...]
    customer_money: bool
    involves_books: bool
    due_basis: str | None = None
    status: str = "open"
    # A positive remaining customer balance need not permit a new request.
    original_vnd: int | None = None
    settled_vnd: int | None = None
    pending_vnd: int | None = None
    max_new_request_vnd: int | None = None
    version: str = ""


@dataclass
class OrderState:
    order_id: str
    merchant_id: str
    channel_code: str
    expected: ExpectedFacts
    attributed_receipt_vnd: int | None
    money_state: str
    books_state: str
    primary_code: str
    open_exposure_vnd: int | None
    transit_vnd: int
    customer_refund_gross_vnd: int
    finding_keys: tuple[str, ...]
    verification: str
    recheck_on: date | None = None
    refund_balance: dict[str, Any] | None = None   # also retained when fully settled or awaiting verification


@dataclass(frozen=True)
class VerificationTask:
    task_key: str
    task_version: str
    merchant_id: str
    kind: str                  # ambiguous_match | coverage_gap | rail_unverified | unexplained_residual | ...
    target: str
    discriminator: str
    candidates: tuple[str, ...]
    gaps: tuple[str, ...]


@dataclass
class FinancialStateRelease:
    release_id: str
    run_mode: RunMode
    may_activate: bool
    as_of: str
    merchant_id: str
    input_versions: dict[str, Any]
    orders: list[OrderState]
    findings: list[Finding]
    obligations: list[Obligation]
    bank_lines: list[BankLineClass]
    allocations: list[Allocation]
    links: list[Link]
    impact_items: list[ImpactItem]
    verification_tasks: list[VerificationTask]
    metrics: dict[str, Any]
    coverage: dict[str, Any]
    capabilities: dict[str, Any]
    integrity: dict[str, Any]
    event_intents: list[dict[str, Any]]
    traces: list[dict[str, Any]]


class IntegrityFailure(Exception):
    def __init__(self, violations: list[str]):
        super().__init__("; ".join(violations[:5]))
        self.violations = violations
