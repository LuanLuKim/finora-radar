"""Bind evidence to one case and one engine evaluation."""
from __future__ import annotations

from backend.contracts.cases import case_order_ids, case_refs
from backend.contracts.trace import case_trace
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease



RECORD_FIELDS = {
    'sales_orders': 'channel_code fulfillment_status oms_payment_status oms_settlement_status order_time '
                    'promise_deliver_by delivered_at cancelled_at customer_payable_vnd oms_paid_amount_vnd currency',
    'payments': 'provider_code method_code initiated_at completed_at status amount_vnd fee_vnd net_vnd',
    'refunds': 'requested_at completed_at status amount_vnd',
    'cod_shipments': 'carrier delivered_at cod_amount_vnd carrier_fee_vnd expected_remit_date '
                     'remittance_status remitted_at',
    'settlements': 'provider_code settlement_date status gross_credit_vnd gross_debit_vnd net_vnd paid_out_at',
    'settlement_lines': 'provider_code line_type amount_vnd',
    'bank_statement': 'booking_date value_date transaction_at amount_vnd',
    'ar_subledger': 'bank_booked_vnd cash_booked_vnd',
    'gl_journal': 'posted_at account_code debit_vnd credit_vnd',
}


class ReleasedCase:
    """Resolve the case and its released evidence neighborhood."""

    def __init__(self, ctx: EvaluationContext, release: FinancialStateRelease, case_key: str) -> None:
        if (ctx.merchant_id != release.merchant_id or ctx.policy.merchant_id != release.merchant_id
                or ctx.snapshot.snapshot_digest != release.input_versions.get('snapshot_digest')
                or ctx.policy.policy_id != release.input_versions.get('policy_id')
                or ctx.as_of.isoformat() != release.as_of):
            raise ValueError('case context does not match release')
        case = next((item for item in case_refs(release, ctx) if item.case_key == case_key), None)
        if case is None:
            raise KeyError('case not found')
        self.case = case
        self.findings = [item for item in release.findings if item.merchant_id == case.merchant_id
                         and item.finding_key in case.finding_keys]
        self.trace = case_trace(ctx, release, case_key)
        order_ids = set(case_order_ids(case, release))
        self.orders = [item for item in release.orders if item.order_id in order_ids]
        merchant_records = {record.ref.short(): record for collection in RECORD_FIELDS
                            for record in ctx.snapshot.records(collection)
                            if record.merchant_id == case.merchant_id}
        seeds = {ref for item in self.findings for ref in item.evidence}
        seeds.update(ref for step in self.trace for ref in step.source_refs)
        seeds.update(f'sales_orders:{order_id}' for order_id in order_ids)
        seeds.update(ref for ref, record in merchant_records.items()
                     if record.collection in {'refunds', 'cod_shipments', 'ar_subledger'}
                     and record.get('order_id') in order_ids)
        seeds.intersection_update(merchant_records)
        links = [link for link in release.links if str(link.source) in merchant_records
                 and str(link.target) in merchant_records]
        neighborhood = seeds | {ref for link in links if str(link.source) in seeds or str(link.target) in seeds
                                for ref in (str(link.source), str(link.target))}
        self.tasks = [task for task in release.verification_tasks if task.merchant_id == case.merchant_id
                      and (task.target in neighborhood or neighborhood.intersection(task.candidates))]
        neighborhood.update(ref for task in self.tasks for ref in (task.target, *task.candidates)
                            if ref in merchant_records)
        self.links = [link for link in links if str(link.source) in neighborhood and str(link.target) in neighborhood
                      and (link.status != 'confirmed' or str(link.source) in seeds or str(link.target) in seeds)]
        self.records = {ref: merchant_records[ref] for ref in sorted(neighborhood)}

    @property
    def open_matches(self) -> tuple[list[str], list[str]]:
        """Unallocated credits that could be this case's money, and every payment they could belong to."""
        refs = {ref for task in self.tasks if task.kind == 'ambiguous_match' and len(task.candidates) > 1
                for ref in (task.target, *task.candidates)}
        credits = sorted(ref for ref in refs if ref.startswith('bank_statement:'))
        return credits, sorted(ref for ref in refs if ref.startswith('payments:')) if credits else []

    @property
    def codes(self) -> list[str]:
        return list(dict.fromkeys([self.case.primary_code, *sorted(item.code for item in self.findings)]))
