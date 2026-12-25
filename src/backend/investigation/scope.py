"""Investigation checks over a shared, case-scoped financial evidence view."""
from __future__ import annotations

from datetime import datetime
from functools import cached_property

from backend.contracts.released_case import RECORD_FIELDS, ReleasedCase
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.engine import index_context
from backend.financial_intelligence.matching import CAPTURE_OK, norm_name, transfer_block
from backend.financial_intelligence.model import FinancialStateRelease
from .missing_rows import suppose
from .remittance import scan_cod
from .case_file import people_of, related_records
from .surplus import explain
from .simulation import AllocationTrial, batch_leads, transfer_leads
from .timing import before_bill


class CaseScope(ReleasedCase):
    def __init__(self, ctx: EvaluationContext, release: FinancialStateRelease, case_key: str) -> None:
        super().__init__(ctx, release, case_key)
        self._ctx, self._release = ctx, release
        self.review_binding = {}
        self.policy_paths = {}
        self.hypothesis_tests = []
        self.double_charge = None            # set by run_investigation, see double_charge.py
        self.cod_checks = {f.scope_id:scan_cod(ctx, release, f) for f in self.findings if f.code == 'COD_NOT_REMITTED'}
        merchant_records = {r.ref.short(): r for coll in RECORD_FIELDS
                            for r in ctx.snapshot.records(coll) if r.merchant_id == ctx.merchant_id} if self.cod_checks else {}
        # Do not expand a possible credit into unrelated transactions via the link graph.
        self.records.update({ref: merchant_records[ref] for check in self.cod_checks.values()
                             for ref in check['source_refs'] if ref in merchant_records})
        if any(row.get('method_code') == 'TRANSFER' or row.collection == 'settlement_lines'
               for row in self.records.values()):
            leads = transfer_leads(self._index, self.records, ctx.engine_config.transfer_window_days)
            self.records.update(sorted({**leads, **batch_leads(self._index, self.records)}.items()))

    @cached_property
    def _index(self):
        return index_context(self._ctx)

    @cached_property
    def trial(self) -> AllocationTrial:
        """A private copy of the matching state, limited to what this case may show."""
        return AllocationTrial(self._index, self.records,
                               {order.order_id: order.expected.investigation_net_vnd for order in self.orders},
                               self._ctx.engine_config.transfer_window_days)

    def widen(self) -> None:
        """Add the leads an investigator may read. Call before the first tool use; findings and links stay as released."""
        extra = related_records(self, self._index, self.records, self._ctx.snapshot, self.case.merchant_id)
        self.records.update(sorted((ref, row) for ref, row in extra.items() if ref not in self.records))

    @cached_property
    def people(self):
        return people_of(self)

    def items_of(self, order_id: str) -> list[str]:
        """What was bought. Payers often name the goods instead of the order code."""
        return [f"{row.get('qty') or 1} x {row.get('product_name')}" for row in self._ctx.snapshot.records('order_lines')
                if row.get('order_id') == order_id and row.get('product_name')][:8]

    def is_customer_credit(self, key: str) -> bool:
        line = self._index.bank_class.get(key)
        return line is not None and line.label == 'customer_transfer'

    def is_free_credit(self, key: str) -> bool:
        return self.is_customer_credit(key) and key not in self._index.bank_payment

    def is_open_transfer(self, key: str) -> bool:
        payment = self._index.payments.get(key)
        return (payment is not None and transfer_block(self._index, payment) is None
                and key not in self._index.paid_by())

    def _is_open_payout(self, payment) -> bool:
        """A carrier or platform collected the money, and no statement of theirs lists this sale yet."""
        return (payment.get('method_code') not in ('TRANSFER', 'CASH') and payment.get('status') in CAPTURE_OK
                and not self._index.lines_by_payment.get(payment.key))

    def part(self, row) -> int | None:
        """What this record adds to the next bank credit, or takes off it. None when it plays no part in one.

        A transfer brings its amount. A partner pays a sale out after its own fee, and subtracts refunds and the
        freight of returned parcels from whatever it pays next.
        """
        if row.collection == 'payments':
            if self.is_open_transfer(row.key):
                return row.get('amount_vnd')
            return row.get('net_vnd') or None if self._is_open_payout(row) else None
        order = row.get('order_id')
        if row.collection == 'refunds':
            taken = any(line.get('amount_vnd') < 0 and 'refund' in (line.get('line_type') or '')
                        for line in self._index.lines_by_order.get(order, ()))
            return -row.get('amount_vnd') if row.get('status') == 'completed' and self.partner_of(row) and not taken else None
        if row.collection == 'cod_shipments':
            sale = self._index.orders.get(order)
            returned = sale is not None and sale.get('fulfillment_status') == 'returned'
            return -row.get('carrier_fee_vnd') if returned and row.get('carrier_fee_vnd') and not self._index.lines_by_order.get(order) else None
        return None

    def partner_of(self, row) -> str | None:
        """The carrier or platform behind a record. For a credit, the contracted partner named as its sender."""
        if row.collection == 'cod_shipments':
            return row.get('carrier')
        if row.collection == 'refunds':
            row = self._index.payments.get(row.get('payment_id'))
        if row is None:
            return None
        if row.collection == 'payments':
            return None if row.get('method_code') in ('TRANSFER', 'CASH') else row.get('provider_code')
        sender = set(norm_name(row.get('counterparty')).casefold().split())
        return next((name for name in self._partners if norm_name(name).casefold() in sender), None)

    @cached_property
    def _partners(self) -> list[str]:
        return sorted({p.get('provider_code') for p in self._index.payments.values() if p.get('provider_code')
                       and p.get('method_code') not in ('TRANSFER', 'CASH')})

    def can_pay(self, credit, row) -> bool:
        """Customers pay their own transfer, after its bill exists. Only the partner that collected a sale can pay it out."""
        return self.partner_of(credit) == self.partner_of(row) and not (row.collection == 'payments' and before_bill(credit, row))

    def check_hypotheses(self, tests: list[dict], as_of: datetime) -> None:
        """Compare like events on the released transaction. Never infer handover from delivery."""
        self.hypothesis_tests = []
        for test in tests:
            for finding in self.findings:
                if finding.code != test['code']:
                    continue
                ref = f'sales_orders:{finding.scope_id}'
                order = self.records.get(ref) if ref in finding.evidence else None
                actual = promised = None
                # There is no verified carrier handover source in the current adapter.
                if test['hypothesis'] == 'late_delivery' and order is not None:
                    actual, promised = order.get('delivered_at'), order.get('promise_deliver_by')
                observed, refs, comparison = 'unknown', [], None
                required = test['required_evidence']
                missing = [label for label, value in zip(required, (actual, promised))
                           if not isinstance(value, datetime) or value.tzinfo is None]
                if required[0] not in missing and actual > as_of:
                    missing.append(required[0])
                if not missing:
                    observed = 'late' if actual > promised else 'on_time'
                    refs = [ref]
                    comparison = dict(actual=actual.isoformat(), promised=promised.isoformat())
                result = test['applicability']
                if result == 'applicable':
                    result = {'late': 'supported', 'on_time': 'contradicted', 'unknown': 'insufficient'}[observed]
                self.hypothesis_tests.append(dict(test, observed=observed, result=result,
                                                  comparison=comparison, source_refs=refs, missing_evidence=missing))

    def review_facts(self) -> list[dict]:
        """Expose the operands of an M1 decision, never recompute it from neighboring records."""
        facts = []
        seen = set()
        for finding in self.findings:
            details = finding.details
            refs = [ref for ref in finding.evidence if ref in self.records]
            if finding.code in {'DUPLICATE_CAPTURE', 'CANCEL_NOT_REFUNDED'} and 'max_new_request_vnd' in details:
                # The retained IDs exclude replay notifications. Keep distinct refunds even at the same amount.
                refs = [ref for ref in refs if ref.startswith(('payments:', 'refunds:', 'sales_orders:'))]
                receipts = {ref: self.records[ref].get('status') for ref in refs if ref.startswith('refunds:')}
                facts.append(dict(kind='refund', source_refs=refs, receipts=receipts, **{key: details[key] for key in (
                    'original_vnd', 'settled_vnd', 'pending_vnd', 'remaining_vnd', 'max_new_request_vnd')}))
            elif finding.code == 'ENG_COVERAGE_UNKNOWN' and any(
                    order.order_id == finding.scope_id and (order.refund_balance or {}).get('status') == 'unverified'
                    for order in self.orders):
                facts.append(dict(kind='unverified_refund', source_refs=refs))
            elif rows := details.get('missing_rows'):
                facts.append(dict(kind='missing_rows', source_refs=refs, rows=rows, supposed=suppose(self, finding.scope_id, rows)))
            elif (finding.code == 'ORDER_MAPPING_ERROR' and details.get('payment_id')
                  and details['payment_id'] not in seen):
                # Both accounting legs refer to a single reallocation.
                payment = f"payments:{details['payment_id']}"
                before = f"sales_orders:{details['from_order_id']}"
                after = f"sales_orders:{details['to_order_id']}"
                if {payment, before, after} <= set(refs):
                    facts.append(dict(kind='mapping', source_refs=[payment, before, after],
                                      payment=payment, oms_order=before, gateway_order=after))
                    seen.add(details['payment_id'])
            elif finding.code == 'COD_NOT_REMITTED':
                check = self.cod_checks[finding.scope_id]
                if check['blocked']:
                    facts.append(dict(kind='reported_remittance', **check))
            elif finding.code == 'PAYOUT_NETTING':
                for ref in refs:
                    record = self.records[ref]
                    if record.collection == 'settlement_lines' and record.get('line_type') == 'penalty':
                        step = next((item for item in self.trace if ref in item.source_refs
                                     and item.step in {'platform_settlement', 'settlement'}), None)
                        path = self.policy_paths.get(finding.code, {})
                        decision = {k: path[k] for k in ('deadline', 'deadline_answer', 'deadline_state',
                                    'agreement_status', 'penalty_basis') if k in path}
                        facts.append(dict(kind='penalty', source_refs=[ref], amount_vnd=record.get('amount_vnd'),
                                          **decision,
                                          expected_vnd=step.expected_vnd if step else None,
                                          actual_vnd=step.actual_vnd if step else None))
            elif finding.code in {'ENG_BATCH_HEADER_GAP', 'ENG_BATCH_BANK_GAP', 'ENG_PAYOUT_REVERSAL'}:
                facts.append(dict(kind='batch', source_refs=refs, **{key: details[key] for key in (
                    'stage', 'lines_vnd', 'header_vnd', 'bank_vnd')}))
        facts = self._statement_conflicts() + facts + explain(self._index, self._ctx.engine_config, {order.order_id for order in self.orders})
        human = self.review_binding.get('human_review', {})
        if human.get('status') in ('disputed', 'reported_remittance'):
            facts.append(dict(kind='human_objection', source_refs=[], signal=human['status'],
                              disposition_version=human['version']))
        return facts

    def _statement_conflicts(self) -> list[dict]:
        """Two partner documents of this case contradict each other, while the case itself is about something else.

        A batch gap is its own case at batch level. An order paid in that batch must still show it, because no amount
        of the order can be settled from a statement that does not add up.
        """
        facts = []
        own = {f.details.get('settlement_id') for f in self.findings if f.code in {
            'ENG_BATCH_HEADER_GAP', 'ENG_BATCH_BANK_GAP', 'ENG_PAYOUT_REVERSAL'}}
        lines = [row for _, row in sorted(self.records.items()) if row.collection == 'settlement_lines']
        for sid in sorted({row.get('settlement_id') for row in lines if row.get('settlement_id')} - own):
            if sid not in self._index.unbalanced_settlements or f'settlements:{sid}' not in self.records:
                continue
            total, header, bank = self._index.settlement_amounts(sid)
            if total != header:
                facts.append(dict(kind='batch', source_refs=[f'settlements:{sid}', *(
                    f'settlement_lines:{row.key}' for row in lines if row.get('settlement_id') == sid)],
                    stage='detail_minus_header', lines_vnd=total, header_vnd=header, bank_vnd=bank))
        for ref, payment in sorted(self.records.items()):
            if payment.collection == 'payments' and payment.get('status') == 'failed' and payment.get('provider_txn_id'):
                paid = [f'settlement_lines:{row.key}' for row in lines if row.get('line_type') == 'sale'
                        and row.get('provider_txn_id') == payment.get('provider_txn_id')
                        and row.get('provider_code') == payment.get('provider_code')]
                if paid:
                    facts.append(dict(kind='failed_but_paid', source_refs=[ref, *paid],
                                      amount_vnd=payment.get('amount_vnd')))
        return facts

    def decision_gaps(self) -> list[dict]:
        """Only unresolved source fields whose answer changes the next verification step."""
        if self.review_binding.get('human_review', {}).get('status') == 'reported_remittance':
            return []
        gaps = {}
        for finding in self.findings:
            for ref in finding.evidence:
                row = self.records.get(ref)
                if row is None:
                    continue
                if (finding.code == 'COD_NOT_REMITTED' and row.collection == 'cod_shipments'
                        and not self.cod_checks[finding.scope_id]['blocked']):
                    field, holder = 'remitted_at', 'carrier'
                    question = f'Hãng đã chuyển tiền thực tế ngày nào cho vận đơn {row.key}?'
                    missing = f'Ngày chuyển tiền thực tế trên chứng từ của hãng cho vận đơn {row.key}.'
                    impact = 'Nếu có, đối chiếu sao kê trước khi yêu cầu hãng chuyển tiền.'
                elif (finding.code in {'DUPLICATE_CAPTURE', 'CANCEL_NOT_REFUNDED'} and finding.details.get('pending_vnd')
                      and row.collection == 'refunds' and row.get('status') == 'pending'):
                    field, holder = 'completed_at', 'payment_provider'
                    question = f'Đối tác đã xác nhận kết quả cuối cùng của yêu cầu hoàn {row.key} chưa?'
                    missing = f'Biên nhận kết quả cuối cùng của yêu cầu hoàn {row.key}.'
                    impact = 'Chờ biên nhận và tính lại số còn phải hoàn trước khi lập yêu cầu mới.'
                else:
                    continue
                if field in row.fields and row.fields[field] is None:
                    gaps[ref, field] = dict(ref=ref, field=field, what=question, holder=holder, impact=impact,
                                            missing=missing)
        return list(gaps.values())

    @property
    def responsible_party(self) -> str | None:
        return next((item.default_owner for item in sorted(self.findings, key=lambda item: item.finding_key)
                     if item.code == self.case.primary_code and item.default_owner), None)
