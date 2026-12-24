"""Constrain catalog options to verified, engine-owned obligations."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from backend.common.canonical import digest
from backend.contracts import ActionKind
from backend.contracts.cases import BOOKS_CODES, cause_status
from backend.financial_intelligence.model import Obligation
from backend.resolution.queries import ANY_FAMILY, REFUND

from .context import RecoveryContext

Basis = Literal['net', 'gross', 'none']
Disposition = frozenset({'no_action', 'wait_and_recheck'})


@dataclass(frozen=True)
class Action:
    code: str
    kind: ActionKind
    family: str
    basis: Basis
    involves_books: bool


@dataclass(frozen=True)
class Option:
    action: Action
    obligations: tuple[Obligation, ...] = ()
    responsible_party: str | None = None
    recheck_on: date | None = None
    deadline: date | None = None
    deadline_risk: bool = False
    evidence_refs: tuple[str, ...] = ()
    checklist: tuple[str, ...] = ()
    preconditions: tuple[str, ...] = ()
    steps: tuple[dict, ...] = ()
    contact: str | None = None
    identifiers: tuple[tuple[str, str], ...] = ()
    sources: tuple[str, ...] = ()
    workflow_owner: str | None = None
    policy_instruction: str | None = None

    def selection_id(self, release_id: str = '') -> str:
        return digest([release_id, self.action.code, self.responsible_party,
                       sorted(item.obligation_id for item in self.obligations)])

    @property
    def amount_vnd(self) -> int:
        if self.action.basis == 'none':
            return 0
        return sum(abs(item.amount_vnd) for item in self.obligations if item.amount_vnd is not None)


def obligation_groups(context: RecoveryContext) -> list[tuple[str, str, tuple[Obligation, ...]]]:
    """Keep unlike obligations and counterparties out of the same approval."""
    findings = {item.finding_key: item for item in context.findings}
    groups = defaultdict(list)
    for item in context.obligations:
        if item.status != 'open' or item.amount_vnd in (None, 0) or not item.counterparty:
            continue
        if item.kind == 'refund_customer' and (item.pending_vnd or (
                item.max_new_request_vnd is not None and item.max_new_request_vnd < item.amount_vnd)):
            continue
        linked = [findings[key] for key in item.finding_keys if key in findings]
        codes = {finding.code for finding in linked}
        if len(codes) != 1 or any(cause_status(finding, context.contested_refs) != 'verified' for finding in linked):
            continue
        code = next(iter(codes))
        if ((context.ref.money_state != 'books_only' and code in BOOKS_CODES)
                or (context.ref.money_state == 'books_only' and not item.involves_books)
                or (item.kind != 'correct_books' and item.amount_vnd < 0)):
            continue
        groups[code, item.kind, item.counterparty].append(item)
    return [(code, kind, tuple(sorted(items, key=lambda item: item.obligation_id)))
            for (code, kind, _), items in sorted(groups.items())]


def permitted(action: Action, kind: str, context: RecoveryContext, basis: Basis, deadline: date | None) -> bool:
    if action.kind in Disposition or action.kind == 'request_data':
        return True
    if action.basis != basis or context.ref.money_state == 'in_transit':
        return False
    if action.kind == 'refund':
        return kind == 'refund_customer' and basis == 'gross'
    if context.ref.cause_status != 'verified' or context.ref.money_state == 'unknown':
        return False
    if action.kind == 'book_correction':
        return kind in {'correct_books', 'allocate_receipt'}
    if action.kind == 'chargeback_response':
        # R13.3: the right to dispute lapses, so an unknown window is a question for the bank, not a claim.
        return kind == 'dispute_debit' and deadline is not None and deadline >= context.cut.date()
    if action.kind == 'claim':
        return (kind in {'collect_from_partner', 'collect_from_customer'}
                and (deadline is None or deadline >= context.cut.date()))
    return False


def overlaps(action: Action, subjects: Iterable[str], blocked: set[tuple[str, str]]) -> bool:
    return action.kind not in Disposition and any(
        (family, subject) in blocked for subject in subjects for family in (action.family, ANY_FAMILY))


def eligible_options(context: RecoveryContext, options: Iterable[Option], blocked: set[tuple[str, str]]) -> list[Option]:
    """Apply in-transit, customer-money and open-action conflict guards."""
    choices, refund_sent = [], (REFUND, context.ref.case_key) in blocked
    for option in options:
        action = option.action
        if context.ref.money_state == 'in_transit' and action.kind not in Disposition:
            continue
        subjects = [item.obligation_id for item in option.obligations] or [context.ref.case_key]
        if overlaps(action, subjects, blocked) or (refund_sent and action.kind == REFUND):
            continue
        choices.append(option)
    refunds = [option for option in choices if option.action.kind == 'refund']
    if context.ref.customer_money and not refund_sent:
        return refunds or [option for option in choices if option.action.kind in Disposition
                           or (option.action.kind == 'request_data'
                               and option.action.family == 'customer_evidence_review')]
    return refunds or choices
