"""Structured recovery checks joined to the authoritative sandbox cause catalog."""
from __future__ import annotations

import csv
import os
from pathlib import Path
from typing import Literal, TypedDict

from .actions import actions_for

ROOT_CAUSES_SOURCE = 'reference/root_causes.csv'
RECOVERY_SOURCE = 'docs/components/c12-policy-engine.md#playbook'
StepKind = Literal['decide', 'send', 'do_elsewhere', 'provide', 'auto']


class PlaybookStep(TypedDict):
    kind: StepKind
    action_code: str
    instruction: str


class Playbook(TypedDict):
    code: str
    is_exception: bool
    loss_stage: str
    default_action_vi: str
    responsible_party: str | None
    action_codes: tuple[str, ...]
    steps: tuple[PlaybookStep, ...]
    evidence_checklist: tuple[str, ...]
    preconditions: tuple[str, ...]
    prohibitions: tuple[str, ...]
    deadline: str | None
    sources: tuple[str, ...]


def _step(kind: StepKind, action: str, instruction: str) -> PlaybookStep:
    return {'kind': kind, 'action_code': action, 'instruction': instruction}


def _plan(steps: tuple[PlaybookStep, ...], evidence: str = '', checks: str = '', prohibited: str = '',
          deadline: str | None = None) -> dict:
    return dict(steps=steps, evidence_checklist=tuple(evidence.split()), preconditions=tuple(checks.split()),
                prohibitions=tuple(prohibited.split()), deadline=deadline)


def _books(evidence: str, checks: str, instruction: str) -> dict:
    return _plan((_step('do_elsewhere', 'correct_books', instruction),), evidence, checks, 'no_partner_claim')


def _refund(checks: str) -> dict:
    return _plan((_step('decide', 'refund_customer', 'Confirm the original charge and any prior refund.'),
                  _step('do_elsewhere', 'refund_customer', 'Refund or void through the original rail outside Finora.')),
                 'provider_txn_id payment_status refund_status', checks, 'no_repeat_refund')


_PLANS = {
    'NONE': _plan((_step('auto', 'no_action', 'No exception; do not open a recovery case.'),)),
    'IN_TRANSIT': _plan((_step('auto', 'wait_and_recheck', 'Recheck after the engine deadline and grace period.'),),
                        'expected_payout_date', 'engine_in_transit', 'no_collection no_loss_booking'),
    'SETTLEMENT_LATE': _plan(
        (_step('send', 'claim_payout', 'Simulate a trace request grouped by expected payout.'),
         _step('auto', 'wait_and_recheck', 'Recheck the bank and partner response.')),
        'settlement_id provider_txn_id bank_reference',
        'engine_past_due not_held refund_and_chargeback_checked grouped_bank_credit_checked no_open_claim'),
    'COD_NOT_REMITTED': _plan(
        (_step('send', 'claim_cod', 'Simulate a net remittance request grouped by carrier and remittance date or batch.'),),
        'tracking_no proof_of_delivery collection_status expected_remit_date',
        'delivered collected_by_carrier engine_past_due no_open_claim', 'no_gross_claim'),
    'PROVIDER_HOLD': _plan(
        (_step('provide', 'provide_hold_evidence', 'Gather supporting records requested for the hold.'),
         _step('send', 'provide_hold_evidence', 'Simulate providing the evidence to the partner.'),
         _step('auto', 'wait_and_recheck', 'Track release; do not present a hold as a missing payout.')),
        'hold_reason order_record proof_of_delivery', 'engine_past_due hold_reason_confirmed', 'no_unconditional_claim'),
    'CHARGEBACK': _plan(
        (_step('provide', 'chargeback_response', 'Collect the acquirer notice, invoice and proof of delivery.'),
         _step('send', 'chargeback_response', 'Simulate a response within the acquirer window.')),
        'acquirer_notice provider_txn_id reason_code invoice proof_of_delivery', 'debit_verified deadline_checked',
        deadline='acquirer_response_deadline'),
    'PAYOUT_NETTING': _plan(
        (_step('provide', 'request_evidence', 'Request the missing terms or records selected by Policy.'),
         _step('send', 'dispute_penalty', 'Check the delivery promise, penalty rate and exceptions. '
               'Seek an adjustment only if the deduction is incorrect.')),
        'settlement_id penalty_line delivered_at promised_at',
        'penalty_not_period_adjustment delivered_on_time within_platform_claim_window no_open_claim',
        'no_order_claim_for_period_adjustment', 'platform_claim_window'),
    'DUPLICATE_CAPTURE': _refund('two_successful_captures_same_order no_existing_refund'),
    'CANCEL_NOT_REFUNDED': _refund('cancelled charge_captured no_existing_refund'),
    'FEE_OVERCHARGE': _plan(
        (_step('decide', 'claim_payout', 'Review materiality by partner and month.'),
         _step('send', 'claim_payout', 'Simulate a request for the proven excess only.')),
        'effective_contract actual_fee fee_difference', 'effective_term_verified excess_verified no_open_claim'),
    'FEE_NOT_ACCRUED': _books('settlement_fee ledger_entries', 'net_received fee_matches_contract',
                              'Accrue the payment fee and reconcile receivables.'),
    'STALE_FEE_SCHEDULE': _books('effective_contract settlement_fee ledger_entries', 'net_received fee_matches_contract',
                                 'Update internal fee schedule and correct the difference.'),
    'REFUND_NOT_SYNCED': _books('refund_record payout_debit ledger_entries', 'refund_already_completed',
                               'Record the refund and adjust revenue and applicable VAT.'),
    'PLATFORM_SUBSIDY_MISSING': _books('subsidy_line ledger_entries', 'subsidy_already_received',
                                      'Recognize and reconcile the platform subsidy.'),
    'COMMISSION_NOT_ACCRUED': _books('commission_line ledger_entries', 'net_received commission_matches_contract',
                                     'Accrue commission and close the residual receivable.'),
    'WITHHOLDING_NOT_ACCRUED': _books('withholding_line ledger_entries', 'withholding_matches_sandbox_contract',
                                      'Accrue sandbox withholding; do not infer a legal tax rate.'),
    'ORDER_MAPPING_ERROR': _books('provider_order_ref order_record ledger_entries', 'correct_order_link_verified',
                                  'Correct the payment link and restore the correct receivable.'),
    'TRANSFER_UNMATCHED': _plan(
        (_step('auto', 'correct_books', 'Suggest candidates without claiming another payment.'),
         _step('decide', 'correct_books', 'Select a supported existing order match.'),
         _step('do_elsewhere', 'correct_books', 'Allocate the received money to the confirmed receivable.')),
        'bank_reference receipt_amount receipt_timestamp candidate_orders', 'bank_receipt_verified match_confirmed',
        'no_double_collection'),
    'PARTIAL_PAYMENT': _plan(
        (_step('decide', 'collect_customer_balance', 'Choose collection of the unpaid balance or adjust the invoice.'),
         _step('send', 'collect_customer_balance', 'Simulate a reminder for only the unpaid balance.'),
         _step('do_elsewhere', 'adjust_invoice', 'Issue an adjustment only if a discount is approved.')),
        'payment_record order_record remaining_balance', 'engine_balance_verified'),
    'SHIPPING_OMITTED': _plan(
        (_step('send', 'claim_payout', 'Simulate claiming only the collected shipping amount omitted from payout.'),),
        'order_shipping payment_record settlement_line', 'shipping_collected shipping_omitted no_open_claim'),
    'FALSE_PAYMENT_SUCCESS': _plan(
        (_step('provide', 'investigate_pos', 'Obtain POS and payment-provider logs.'),
         _step('auto', 'investigate_pos', 'Cross-check the provider result.'),
         _step('decide', 'collect_customer_balance', 'Determine whether collection or a books correction is appropriate.'),
         _step('send', 'collect_customer_balance', 'Simulate a reminder only for the confirmed unpaid balance.'),
         _step('do_elsewhere', 'adjust_invoice', 'Correct the closed receivable if that path is approved.')),
        'pos_log provider_status ledger_entries', 'no_successful_payment_verified', 'no_closed_receivable_without_review'),
    'CASH_DRAWER_SHORT': _plan(
        (_step('provide', 'request_evidence', 'Obtain the cash-count record.'),
         _step('decide', 'correct_books', 'Choose reimbursement or recognize the shortfall.'),
         _step('do_elsewhere', 'correct_books', 'Record the confirmed difference outside Finora.')),
        'cash_count report_of_shortfall ledger_entries', 'cash_count_verified', 'no_partner_claim'),
    'ENG_BOOKS_MISMATCH': _books('ledger_entries', '',
                                 'Compare the posted accounts with the source and correct the wrong entry.'),
}
# Causes the engine names itself. The case catalog has no row for them.
_ENGINE_CAUSES = (dict(root_cause_code='ENG_BOOKS_MISMATCH', is_exception='1', loss_stage='accounting',
                       default_owner='merchant_finance',
                       default_action_vi='Đối chiếu bút toán với chứng từ gốc, sửa bút toán sai trên phần mềm kế toán.'),)


def load_playbooks(dataset: str | Path) -> dict[str, Playbook]:
    with (Path(dataset) / ROOT_CAUSES_SOURCE).open(encoding='utf-8-sig', newline='') as stream:
        return {row['root_cause_code']: _playbook(row) for row in (*_ENGINE_CAUSES, *csv.DictReader(stream))}


def _playbook(row: dict[str, str]) -> Playbook:
    code = row['root_cause_code']
    action_codes = tuple(item.action_code for item in actions_for(code))
    plan = _PLANS.get(code, _plan((_step('auto', 'no_action', 'No approved playbook; do not initiate recovery.'),)))
    return Playbook(code=code, is_exception=row['is_exception'] == '1', loss_stage=row['loss_stage'],
                    responsible_party=row['default_owner'] or None, default_action_vi=row['default_action_vi'],
                    action_codes=action_codes, sources=(ROOT_CAUSES_SOURCE, RECOVERY_SOURCE), **plan)


def get_playbook(code: str, *, dataset: str | Path | None = None) -> Playbook | None:
    if dataset is None:
        from backend.common.paths import DEFAULT_DATASET

        dataset = os.environ.get('FINORA_DATASET') or DEFAULT_DATASET
    try:
        return load_playbooks(dataset).get(code)
    except FileNotFoundError:
        return None
