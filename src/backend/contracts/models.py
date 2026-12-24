"""Shared JSON contracts for the MVP components."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Literal, Self, get_args, get_origin, get_type_hints

CauseStatus = Literal['verified', 'suspected', 'unknown']
ActionKind = Literal['claim', 'refund', 'book_correction', 'wait_and_recheck', 'request_data',
                     'chargeback_response', 'no_action']
Source = Literal['ai', 'fallback']


class JsonContract:
    """Round-trip declared nested contracts as JSON objects."""

    __slots__ = ()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        hints = get_type_hints(cls)
        return cls(**{item.name: _decode(hints[item.name], data[item.name])
                      for item in fields(cls) if item.name in data})


def _decode(annotation: object, value: object) -> object:
    if value is None:
        return value
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is list:
        return [_decode(args[0], item) for item in value]
    if isinstance(annotation, type) and issubclass(annotation, JsonContract):
        return annotation.from_dict(value)
    for option in args:
        if isinstance(value, dict) and isinstance(option, type) and issubclass(option, JsonContract):
            return option.from_dict(value)
    return value


@dataclass(frozen=True)
class CaseRef(JsonContract):
    case_key: str
    merchant_id: str
    release_id: str
    finding_keys: list[str]
    obligation_ids: list[str]
    primary_code: str
    cause_status: CauseStatus
    money_state: str
    amount_at_stake_vnd: int | None
    customer_money: bool
    involves_books: bool
    first_divergence_step: str | None = None


@dataclass(frozen=True)
class TraceStep(JsonContract):
    step: str
    expected_vnd: int | None
    actual_vnd: int | None
    deduction_vnd: int | None
    source_refs: list[str]
    status: Literal['ok', 'diverged', 'pending', 'missing']


@dataclass(frozen=True)
class KnowledgeItem(JsonContract):
    item_id: str
    merchant_id: str
    tier: Literal['policy', 'observed', 'verified', 'hypothesis']
    subject: dict[str, str | None]
    statement: str
    evidence_basis: Literal['policy_source', 'record_backed', 'human_confirmed']
    source_refs: list[str]
    created_by: str
    confirmed_by: str | None
    status: Literal['active', 'pending', 'rejected', 'superseded', 'expired']
    version: int
    valid_from: str
    valid_to: str | None = None
    invalidated_by: str | None = None


@dataclass(frozen=True)
class PatternAlert(JsonContract):
    alert_id: str
    merchant_id: str
    type: Literal['recurring', 'channel_concentration', 'major_incident']
    subject: dict[str, str | None]
    case_keys: list[str]
    metric: dict
    threshold: dict
    created_at: str
    escalated_to_owner_by: str | None = None


@dataclass(frozen=True)
class SimilarCase(JsonContract):
    case_key: str
    score: float
    matched_features: list[str]
    outcome: dict


@dataclass(frozen=True)
class Claim(JsonContract):
    statement: str
    ref: str
    field: str
    relation: Literal['eq', 'gt', 'lt', 'before', 'after', 'missing', 'present', 'mentions']
    value: object
    stance: Literal['supporting', 'contradicting']


@dataclass(frozen=True)
class InvestigationReport(JsonContract):
    report_id: str
    case_key: str
    merchant_id: str
    release_id: str
    cause_codes: list[str]
    cause_status: CauseStatus
    ai_assessment: Literal['agrees', 'alternative_suspected', 'insufficient']
    explanation: dict[str, str]
    claims: list[Claim]
    rejected_claims: list[dict]
    missing_data: list[dict]
    amount_at_stake_vnd: int | None
    responsible_party: str | None
    knowledge_used: list[str]
    similar_cases: list[SimilarCase]
    questions_for_accountant: list[str]
    proposed_hypotheses: list[dict]
    source: Source
    model: str | None
    prompt_version: str
    cache_key: str | None
    trace: dict


@dataclass(frozen=True)
class HumanDisposition(JsonContract):
    case_key: str
    disposition: Literal['confirmed', 'corrected', 'rejected']
    corrected_code: str | None
    note: str
    actor: str
    at: str
    save_as_knowledge: bool


@dataclass(frozen=True)
class ResolutionProposal(JsonContract):
    proposal_id: str
    case_key: str
    version: int
    action_code: str
    action_kind: ActionKind
    recheck_on: str | None
    rationale: str
    knowledge_cited: list[str]
    responsible_party: str | None
    evidence_checklist: list[str]
    recoverable_vnd: int
    amount_basis: Literal['net', 'gross', 'none']
    priority_rank: int
    preconditions: list[str]
    approval_requirement: dict
    draft_package: dict[str, str] | None
    source: Source
    valid_actions: list[str]
    involves_books: bool = False
    decision_review: dict | None = None


@dataclass(frozen=True)
class ApprovalRecord(JsonContract):
    proposal_id: str
    proposal_version: int
    actor: str
    role: str
    decision: Literal['approve', 'reject']
    note: str
    at: str
    step: Literal[1, 2]
    refund_verification: dict | None = None


@dataclass(frozen=True)
class CaseLifecycle(JsonContract):
    status: Literal['open', 'proposed', 'awaiting_confirmation', 'awaiting_approval', 'approved', 'sent_simulated', 'handed_off',
                    'awaiting_response', 'resolved', 'reopened', 'rejected', 'watching', 'no_action']
    outcome_attribution: Literal['self_arrived', 'after_intervention', 'attributed_recovery'] | None = None


@dataclass(frozen=True)
class ConsentRecord(JsonContract):
    merchant_id: str
    purpose: Literal['financing_share', 'bank_service_offer']
    granted_by: str
    granted_at: str
    revoked_at: str | None = None
