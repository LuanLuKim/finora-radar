"""Ground optional accountant advice in the case's own source documents."""
from __future__ import annotations

import re

from backend.agents.pii import REDACTED
from backend.agents.schema import check_schema
from backend.common.canonical import to_plain
from backend.financial_intelligence.context import EvaluationContext
from backend.governance.validation import NarrativeReview, grounded_facts, group_money

from .actions import Option
from .context import RecoveryContext

# Only structured source fields. Exclude payer, bank account, contact and free text.
_FIELDS = {
    'sales_orders': 'channel_code order_time fulfillment_status promise_deliver_by delivered_at cancelled_at '
                    'customer_payable_vnd shipping_customer_vnd oms_payment_status oms_paid_amount_vnd oms_settlement_status',
    'payments': 'order_id provider_code method_code provider_txn_id initiated_at completed_at status '
                'amount_vnd fee_vnd net_vnd',
    'refunds': 'payment_id requested_at completed_at status amount_vnd',
    'cod_shipments': 'order_id carrier tracking_no picked_at delivered_at cod_amount_vnd carrier_fee_vnd '
                     'expected_remit_date remittance_status remitted_at',
    'settlement_lines': 'settlement_id provider_code provider_txn_id line_type amount_vnd',
    'settlements': 'provider_code settlement_date paid_out_at status gross_credit_vnd gross_debit_vnd net_vnd',
    'bank_statement': 'booking_date value_date amount_vnd',
    'ar_subledger': 'order_id updated_at invoice_ar_vnd bank_booked_vnd cash_booked_vnd fee_booked_vnd '
                    'commission_booked_vnd withholding_booked_vnd shipping_expense_booked_vnd open_ar_vnd '
                    'revenue_511_vnd liability_3387_vnd',
    'cash_drawer_daily': 'business_date expected_cash_vnd counted_cash_vnd variance_vnd',
}


def source_records(ctx: EvaluationContext, case: RecoveryContext) -> dict:
    """Resolve only records referenced by the released case, plus the parent batch of its lines."""
    refs = {ref for step in case.trace for ref in step.source_refs}
    refs.update(ref for finding in case.findings for ref in finding.evidence)
    refs.update(f"settlements:{line.get('settlement_id')}" for line in ctx.snapshot.records('settlement_lines')
                if line.merchant_id == case.ref.merchant_id and line.ref.short() in refs and line.get('settlement_id'))
    records = {}
    for collection, fields in _FIELDS.items():
        for record in ctx.snapshot.records(collection):
            ref = record.ref.short()
            if record.merchant_id == case.ref.merchant_id and ref in refs:
                records[ref] = {key: record.get(key) for key in fields.split() if key in record.fields}
    for order in case.orders:
        ref = f'sales_orders:{order.order_id}'
        if ref in records:
            expected = order.expected
            for check in case.cod_checks:
                if check['blocked']:
                    records[ref]['unverified_payout_leads'] = {k:check[k] for k in (
                        'reported', 'credit_count', 'batch_count', 'missing')}
            if order.refund_balance:
                # Distinguish an outstanding balance from a second instruction to the same provider.
                balance = order.refund_balance
                records[ref]['refund_balance'] = {key: balance[key] for key in (
                    'status', 'original_vnd', 'settled_vnd', 'pending_vnd', 'remaining_vnd', 'max_new_request_vnd')}
                records[ref]['refund_balance']['allocations'] = [
                    {key: part[key] for key in ('payment_id', 'original_vnd', 'settled_vnd',
                                                'pending_vnd', 'remaining_vnd', 'refund_ids')}
                    for part in balance.get('refund_allocations', ())]
            records[ref]['engine_expectation'] = dict(contractual_net_vnd=expected.contractual_net_vnd,
                                                       components=expected.components,
                                                       expected_payout_date=expected.expected_payout_date,
                                                       due_with_grace=expected.due_with_grace)
    return to_plain(records)


_SECTION = dict(type='object', required=['title', 'body', 'refs'], additionalProperties=False, properties={
    'title': {'type': 'string', 'minLength': 1, 'maxLength': 90},
    'body': {'type': 'string', 'minLength': 1, 'maxLength': 500},
    'refs': {'type': 'array', 'maxItems': 8, 'items': {'type': 'string'}},
})
_IDENTIFIER = re.compile(r'\b(?:[a-z_]+:[\w|-]+|[a-z_]+(?:-[a-z0-9]+)+|[a-z_]+\d+)\b', re.I)
# Reject shorthand that the shared whole-VND and calendar-date validator cannot check.
_SHORTHAND = re.compile(r'\d\s*(?:k|nghìn|ngàn|triệu|tỷ|tỉ|tr)\b|\b\d{1,2}[.-]\d{1,2}[.-]\d{2,4}\b|'
                         r'\b\d{1,2}/\d{1,2}/\d{2}\b|\bT\+\d+', re.I)
_UNSAFE = re.compile(r'https?://|\b(?:không cần (?:xin )?(?:duyệt|phê duyệt)|(?:hoàn|chuyển) (?:tiền )?ngay|'
                     r'đã (?:chốt|đóng hồ sơ|phê duyệt|chuyển tiền|hoàn tất hoàn tiền)|'
                     r'(?:tự động|tự ý) (?:hoàn|chuyển|ghi sổ|duyệt))\b', re.I)


def _check_section(section: object, safe: dict, option: Option, review: NarrativeReview) -> str | None:
    if not check_schema(section, _SECTION):
        return 'invalid_section'
    refs = section['refs']
    if any(ref not in safe['source_records'] or REDACTED in ref for ref in refs):
        return 'invalid_ref'
    records = [safe['source_records'][ref] for ref in refs]
    cited = set(refs)
    steps = [step for step in safe['trace'] if step['source_refs'] and set(step['source_refs']) <= cited]
    # Never let amounts from another option, record or similar case justify an assertion.
    selected = [safe['as_of'], option.deadline, option.recheck_on]
    if cited.intersection(option.evidence_refs):
        selected.append(option.amount_vnd)
    numbers, dates = grounded_facts(records, steps, selected if refs else [])
    checker = NarrativeReview(numbers, dates, review.in_transit, review.settled, penalty_review=review.penalty_review,
                              case_check=review.case_check)
    ids = {ref.split(':', 1)[-1] for ref in refs}
    ids.update(value for row in records for key, value in row.items()
               if key.endswith(('_id', '_no')) and isinstance(value, str))
    for field, limit in (('title', 90), ('body', 500)):
        text = section[field]
        if not checker.text(field, re.sub('vnđ', 'VND', text, flags=re.I), '', limit):
            return checker.trace[field]['reason']
        if _SHORTHAND.search(text):
            return 'unsupported_number_format'
        if _UNSAFE.search(text):
            return 'unsafe_instruction'
        if any(match[0] not in ids and match[0] not in refs for match in _IDENTIFIER.finditer(text)):
            return 'invalid_identifier'
    return None


def review_sections(rows: object, safe: dict, option: Option, review: NarrativeReview) -> tuple[list, list]:
    """Omit unsafe sections independently, without altering any executable plan fields."""
    if review.unavailable or rows is None:
        return [], []
    if not isinstance(rows, list):
        return [], [{'reason': 'invalid_list'}]
    kept, checks = [], []
    for index, section in enumerate(rows):
        reason = _check_section(section, safe, option, review)
        if reason:
            checks.append({'index': index, 'reason': reason})
            continue
        kept.append(dict(title=section['title'].strip(), body=group_money(section['body'].strip()),
                         refs=list(dict.fromkeys(section['refs']))))
        if len(kept) == 6:
            break
    return kept, checks
