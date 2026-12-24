"""Evaluate positive C02 evidence; progress notes cannot settle a case."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal

from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease
from backend.financial_intelligence.receipt_evidence import incremental_receipts, verified_batch

Attribution = Literal['self_arrived', 'after_intervention', 'attributed_recovery']


@dataclass(frozen=True)
class VerifiedOutcome:
    amount_vnd: int
    effective_at: datetime | None
    request_ref: str | None = None
    scope_key: str | None = None
    simulated: bool = False
    evidence_refs: tuple[str, ...] = ()
    upper_bound: datetime | None = None


def classify(outcome: VerifiedOutcome, handoff: dict | None) -> Attribution | None:
    if outcome.simulated:
        return None
    if handoff is None:
        return 'self_arrived'
    handed_at = datetime.fromisoformat(handoff['at'])
    if outcome.effective_at is None:
        return 'self_arrived' if outcome.upper_bound and outcome.upper_bound <= handed_at else None
    if outcome.effective_at <= handed_at:
        return 'self_arrived'
    if not handoff.get('simulated') and outcome.request_ref == handoff['handoff_id'] and outcome.request_ref:
        return 'attributed_recovery'
    return 'after_intervention'


def recheck_due(status: str, recheck_on: str | None, as_of: date) -> bool:
    return status in {'watching', 'no_action'} and bool(recheck_on and date.fromisoformat(recheck_on) <= as_of)


def _settled_refund(ctx, release, case, proposal, cut):
    """A late receipt may complete an old refund at the same financial cut."""
    if len(case['order_ids']) != 1:
        return None
    oid = case['order_ids'][0]
    state = next((row for row in release.orders if row.order_id == oid and
                  row.merchant_id == release.merchant_id), None)
    balance = state.refund_balance if state else None
    if not balance or balance.get('status') != 'settled' or balance.get('remaining_vnd') != 0:
        return None
    current = balance['refund_allocations']
    previous = proposal.get('refund_allocations', ())
    expected = {row['payment_id']: row['original_vnd'] for row in previous}
    if not expected or expected != {row['payment_id']: row['original_vnd'] for row in current}:
        return None
    remaining = sum(row['remaining_vnd'] for row in previous)
    if not remaining or remaining != proposal.get('refund_remaining_vnd'):
        return None
    links = {ref: row['payment_id'] for row in current for ref in row['refund_ids']}
    receipts = [r for r in ctx.snapshot.records('refunds') if r.merchant_id == release.merchant_id
                and r.get('order_id') == oid and r.key in links and links[r.key] == r.get('payment_id')
                and r.get('status') == 'completed' and r.get('completed_at') and r.get('completed_at') <= cut]
    if any(sum(r.get('amount_vnd') for r in receipts if r.get('payment_id') == pid) != amount
           for pid, amount in expected.items()):
        return None
    return VerifiedOutcome(remaining, max(r.get('completed_at') for r in receipts),
                           evidence_refs=tuple(sorted(f'refunds:{r.key}' for r in receipts)), upper_bound=cut)


def _corrected_books(ctx, release, case, proposal, cut):
    """The ledger rows the plan named now agree with settlement lines that did not change."""
    orders, named = set(case['order_ids']), set(proposal['evidence_refs'])
    states = [row for row in release.orders if row.order_id in orders]
    ledger = [row for row in ctx.snapshot.records('ar_subledger') if row.merchant_id == release.merchant_id
              and row.get('order_id') in orders]
    refs = {str(row.source) for row in release.allocations if row.layer == 'settlement->order'
            and row.target and row.target.key in orders} | {f'ar_subledger:{row.key}' for row in ledger}
    days = [row.get('updated_at') for row in ledger]
    if (len(states) != len(orders) or any(row.books_state != 'consistent' for row in states)
            or len(ledger) != len(orders) or not refs <= named or not all(day and day <= cut for day in days)):
        return None
    return VerifiedOutcome(proposal['recoverable_vnd'], max(days), evidence_refs=tuple(sorted(refs)), upper_bound=cut)


def _paying_partner(ctx, release, order_ids):
    """The one provider whose settlement lines carry these orders. A request for documents names none."""
    lines = {str(row.source).partition(':')[2] for row in release.allocations if row.layer == 'settlement->order'
             and row.target and row.target.key in order_ids}
    headers = {row.get('settlement_id') for row in ctx.snapshot.records('settlement_lines')
               if row.merchant_id == release.merchant_id and row.key in lines}
    partners = {row.get('provider_code') for row in ctx.snapshot.records('settlements')
                if row.merchant_id == release.merchant_id and row.key in headers}
    return partners.pop() if len(partners) == 1 else None


def verified_outcome(release: FinancialStateRelease, case: dict, proposal: dict, *,
                     ctx: EvaluationContext | None = None,
                     base_lines: Callable[[str], frozenset[str] | None] = lambda _: None) -> VerifiedOutcome | None:
    """Use explicit exact-binding evaluations or positive, settled bank allocations.

    ``base_lines`` gives the bank lines of the release a plan was made on, when that release is archived.
    """
    case_ref = case['case_ref']
    if case_ref['merchant_id'] != release.merchant_id:
        raise PermissionError('outcome outside merchant scope')
    order_ids = set(case['order_ids'])
    # A request for documents binds no obligation. The money it asks about is the money of the case.
    request = proposal.get('action_kind') == 'request_data' and not proposal.get('obligation_ids')
    obligation_ids = set(case_ref['obligation_ids'] if request else
                         proposal.get('obligation_ids', case_ref['obligation_ids']))
    cut = datetime.fromisoformat(release.as_of)
    prior = datetime.fromisoformat(proposal.get('release_as_of', release.as_of))
    if (ctx is None or ctx.merchant_id != release.merchant_id
            or ctx.snapshot.snapshot_digest != release.input_versions.get('snapshot_digest')
            or ctx.as_of != cut
            or not release.may_activate or not obligation_ids or release.release_id == case_ref['release_id']
            or cut < prior):
        return None
    if proposal.get('obligation_kind') == 'refund_customer' and proposal.get('refund_allocations'):
        return _settled_refund(ctx, release, case, proposal, cut)
    if proposal.get('settlement_id') and case_ref['case_key'] == 'BATCH-' + proposal['settlement_id']:
        matched = verified_batch(ctx, release, proposal)
        if not matched:
            return None
        last_day, refs = matched
        upper = min(cut, datetime.combine(last_day + timedelta(days=1), time.min, cut.tzinfo))
        return VerifiedOutcome(proposal['recoverable_vnd'], None, evidence_refs=refs, upper_bound=upper)
    findings = {item.finding_key: item for item in release.findings}
    if any(item.status == 'open' and item.amount_vnd != 0 and
           (item.obligation_id in obligation_ids or (
               item.kind in {proposal.get('obligation_kind'), 'watch', 'collect_from_partner'} and any(
                   findings[key].scope_id in order_ids for key in item.finding_keys if key in findings)))
           for item in release.obligations):
        return None
    for event in release.event_intents:
        if (event.get('event') != 'OutcomeVerified' or event.get('merchant_id') != release.merchant_id
                or event.get('release_id') != release.release_id or event.get('case_key') != case_ref['case_key']
                or event.get('previous_release_id') != proposal.get('release_id')
                or set(event.get('obligation_ids', ())) != obligation_ids or event.get('remaining_vnd') != 0
                or not event.get('evidence_refs') or type(event.get('amount_vnd')) is not int
                or event['amount_vnd'] != proposal.get('recoverable_vnd', 0) or event.get('simulated')):
            continue
        try:
            effective = datetime.fromisoformat(event['effective_at']) if event.get('effective_at') else None
        except (TypeError, ValueError):
            continue
        if effective is None or effective.tzinfo is None or not prior < effective <= cut:
            continue
        return VerifiedOutcome(event['amount_vnd'], effective, event.get('request_ref'), event.get('scope_key'),
                               bool(event.get('simulated')), tuple(event['evidence_refs']), cut)
    if proposal.get('obligation_kind') == 'correct_books':
        return _corrected_books(ctx, release, case, proposal, cut)
    known = base_lines(proposal['release_id']) if proposal.get('release_id') else None
    if len(order_ids) != 1 or (cut == prior and known is None):
        return None
    if not request and (proposal.get('obligation_kind') not in {'collect_from_partner', 'watch'}
                        or proposal.get('action_kind') not in {'wait_and_recheck', 'no_action', 'claim'}):
        return None
    state = next((item for item in release.orders if item.order_id in order_ids), None)
    if state is None or state.merchant_id != release.merchant_id or state.money_state != 'received':
        return None
    minimum = proposal.get('recoverable_vnd') or case_ref['amount_at_stake_vnd']
    if not minimum or state.attributed_receipt_vnd is None or state.attributed_receipt_vnd < minimum:
        return None
    amount, dates, refs = incremental_receipts(ctx, release, order_ids, prior.date(), cut.date(),
                                               _paying_partner(ctx, release, order_ids) if request
                                               else proposal.get('responsible_party'), known=known)
    if amount < minimum or not dates:
        return None
    upper = min(cut, datetime.combine(max(dates) + timedelta(days=1), time.min, cut.tzinfo))
    return VerifiedOutcome(minimum, None, evidence_refs=refs, upper_bound=upper)
