"""H1 residual obligations and the merchant cash-flow bridge. Pure functions over one release.

Every amount comes from an allocation, an expected component or an obligation of the release. Nothing here derives a
bucket from the difference between two totals: money that no obligation explains is reported as unexplained and makes the
bridge incomplete.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping

from .model import Dim, FinancialStateRelease

RECEIVABLE = frozenset({'collect_from_partner', 'collect_from_customer', 'dispute_debit', 'verify_settlement'})
PENDING = 'watch'
_LATE = frozenset({'SETTLEMENT_LATE', 'COD_NOT_REMITTED', 'PROVIDER_HOLD'})
_UNRESOLVED = frozenset({'ENG_COVERAGE_UNKNOWN', 'ENG_AMBIGUOUS_MATCH', 'TRANSFER_UNMATCHED', 'FALSE_PAYMENT_SUCCESS'})
BUCKETS = ('received', 'fee', 'refund', 'pending', 'outstanding', 'unverified')


def _key(ref) -> str:
    return str(ref).split(':', 1)[1]


def claimed_batches(release: FinancialStateRelease, settlements: Iterable[Mapping]) -> dict[str, tuple[str, ...]]:
    """Orders whose batch the partner reports as paid while no bank credit is linked to it: order -> batches."""
    paid = {row['settlement_id'] for row in settlements if row.get('status') == 'paid' and row.get('bank_reference')}
    banked = {_key(a.target) for a in release.allocations if a.layer == 'bank->settlement'}
    owner = {link.source.key: link.target.key for link in release.links
             if link.relation == 'line->order' and link.status == 'confirmed'}
    batches = defaultdict(set)
    for row in settlements:
        if row['settlement_id'] in paid - banked:
            for line in row.get('line_ids', ()):
                if line in owner:
                    batches[owner[line]].add(row['settlement_id'])
    return {order: tuple(sorted(found)) for order, found in batches.items()}


def build_residual(release: FinancialStateRelease, order_ids: Collection[str]) -> dict:
    """What is still owed for these orders after every link that can be made, by direction and never netted."""
    wanted = set(order_ids)
    orders = [order for order in release.orders if order.order_id in wanted]
    findings = {f.finding_key: f for f in release.findings}
    selected = {key for order in orders for key in order.finding_keys if key in findings}
    listed = {oid for key in selected for oid in findings[key].obligation_ids}
    obligations = {}
    for item in release.obligations:
        if item.obligation_id in listed or selected & set(item.finding_keys):
            obligations.setdefault(item.obligation_id, item)

    seen_impacts, rows = set(), []
    for item in sorted(obligations.values(), key=lambda o: o.obligation_id):
        if item.involves_books and not item.customer_money and item.kind == 'correct_books':
            continue                                  # an accounting entry moves no money
        impacts = frozenset(item.impact_keys)
        if impacts and impacts <= seen_impacts:
            continue                                  # the same economic amount reached through a second obligation
        seen_impacts |= impacts
        codes = sorted({findings[key].code for key in item.finding_keys if key in findings})
        direction = ('customer_payable' if item.customer_money else 'pending' if item.kind == PENDING
                     else 'receivable' if item.kind in RECEIVABLE else 'other')
        rows.append(dict(obligation_id=item.obligation_id, kind=item.kind, direction=direction,
                         counterparty=item.counterparty, amount_vnd=item.amount_vnd, codes=codes,
                         order_ids=sorted({findings[k].scope_id for k in item.finding_keys
                                           if k in findings and findings[k].scope_type == 'order'})))

    def total(direction):
        amounts = [row['amount_vnd'] for row in rows if row['direction'] == direction]
        return None if any(amount is None for amount in amounts) else sum(amounts)

    unknown = sorted(order.order_id for order in orders if order.money_state in {'unknown', 'batch_review'})
    batch = []
    for f in release.findings:
        members = {_key(e) for e in f.evidence if e.startswith('sales_orders:')} | set(f.details.get('order_ids') or ())
        if f.scope_type != 'order' and wanted & members:
            amounts = [o.amount_vnd for o in release.obligations if o.obligation_id in f.obligation_ids]
            batch.append(dict(scope=f.scope_id, code=f.code, order_ids=sorted(members),
                              amount_vnd=sum(amounts) if amounts and None not in amounts else None))
    return dict(order_ids=sorted(order.order_id for order in orders), missing_order_ids=sorted(wanted - {
                o.order_id for o in orders}), obligations=rows, receivable_vnd=total('receivable'),
                customer_payable_vnd=total('customer_payable'), pending_vnd=total('pending'),
                unknown_order_ids=unknown, batch_reviews=batch,
                is_settled=bool(orders) and not (rows or unknown or batch))


def _refund(order_id: str, refunds: Iterable[Mapping], as_of) -> int | None:
    """Count one provider refund once, however many documents repeat it."""
    seen = {}
    for row in refunds:
        if row.get('order_id') == order_id and row.get('status') == 'completed' and row.get('completed_at') \
                and row['completed_at'] <= as_of:
            key = row.get('provider_refund_id') or row['refund_id']
            if seen.setdefault(key, row['amount_vnd']) != row['amount_vnd']:
                return None
    return sum(seen.values())


def build_cashflow(release: FinancialStateRelease, *, order_ids: Collection[str], refunds: Iterable[Mapping] = (),
                   settlements: Iterable[Mapping] = (), as_of=None) -> dict:
    """Bridge gross sales to money the bank confirms. Unknown stays null, it is never filled with the remainder."""
    refunds, wanted = tuple(refunds), set(order_ids)
    claimed = claimed_batches(release, tuple(settlements))
    findings = {f.finding_key: f for f in release.findings}
    obligations = {o.obligation_id: o for o in release.obligations}
    totals = dict.fromkeys(BUCKETS, 0)
    unknown_buckets, reasons, rows, incomplete = set(), set(), [], []
    gross = customer_payable = excess = 0

    def put(bucket, amount, order, reason, evidence, batch=None):
        rows.append(dict(bucket=bucket, amount_vnd=amount, order_id=order, batch_id=batch, reason=reason,
                         evidence_ids=sorted(evidence)))
        if amount is None:
            unknown_buckets.add(bucket)
        else:
            totals[bucket] += amount

    for order in sorted((o for o in release.orders if o.order_id in wanted), key=lambda o: o.order_id):
        facts, oid = order.expected, order.order_id
        base = [f'sales_orders:{oid}']
        if not facts.eligible or facts.components is None:
            if facts.capture_basis == 'none':
                continue                              # nothing was captured, so there is no sale to bridge
            put('unverified', None, oid, 'EXPECTATION_UNKNOWN', base)
            reasons.add('EXPECTATION_UNKNOWN')
            continue
        sale = facts.components['sale'] + facts.components['platform_subsidy']
        fee = -(sum(facts.components.values()) - sale)
        refund = _refund(oid, refunds, as_of) if as_of is not None else 0
        gross += sale
        put('fee', fee, oid, 'CONTRACT_FEE', base + [f'merchant_provider_contracts:{facts.contract_id}'])
        if refund is None or refund:
            reason = 'REFUND_CONFLICT' if refund is None else 'COMPLETED_REFUND'
            if refund is None:
                reasons.add(reason)
            put('refund', refund, oid, reason,
                base + [f"refunds:{r['refund_id']}" for r in refunds if r.get('order_id') == oid])
        net = None if refund is None else sale - fee - refund
        own = [findings[key] for key in order.finding_keys if key in findings]
        over = sum(i.amount_vnd for i in release.impact_items
                   if i.order_id == oid and i.dimension is Dim.EXCESS)
        excess += over
        customer_payable += order.customer_refund_gross_vnd or 0
        received = order.attributed_receipt_vnd
        if received is None:
            put('unverified', net, oid, 'RECEIPT_NOT_ALLOCATED', base)
            reasons.add('RECEIPT_NOT_ALLOCATED')
            continue
        received -= over
        if received:
            put('received', received, oid, 'BANK_CREDIT_ALLOCATED', base)
        left, seen = None if net is None else net - received, set()
        for finding in own:
            for ref in finding.obligation_ids:
                item = obligations.get(ref)
                if item is None or ref in seen or item.customer_money or item.kind == 'correct_books':
                    continue
                seen.add(ref)
                amount, evidence = item.amount_vnd, finding.evidence
                if item.kind == PENDING:
                    bucket, reason, batch = 'pending', 'WITHIN_DEADLINE', None
                elif finding.code in _LATE and oid in claimed:
                    batch = claimed[oid][0]
                    bucket, reason = 'unverified', 'PARTNER_REPORTS_PAID_BANK_SILENT'
                    evidence = (*evidence, *(f'settlements:{sid}' for sid in claimed[oid]))
                elif finding.verification_status != 'record_backed':
                    bucket, reason, batch = 'unverified', 'NEEDS_VERIFICATION', None
                else:
                    bucket, reason, batch = 'outstanding', finding.code, None
                put(bucket, amount, oid, reason, evidence, batch)
                left = None if amount is None or left is None else left - amount
        if any(f.code in _UNRESOLVED for f in own) and left:
            put('unverified', left, oid, 'STATUS_UNKNOWN', base)
            reasons.add('STATUS_UNKNOWN')
            left = 0
        if left is None:
            reasons.add('AMOUNT_UNKNOWN')
        elif left:
            incomplete.append(dict(order_id=oid, amount_vnd=left))
            reasons.add('UNEXPLAINED_RESIDUAL')

    unapplied = sum(a.amount_vnd for a in release.allocations if a.layer == 'bank->unapplied')
    if unapplied:
        reasons.add('UNALLOCATED_BANK_CREDIT')
    missing = sorted(wanted - {o.order_id for o in release.orders})
    if missing:
        reasons.add('ORDER_NOT_IN_RELEASE')
    value = {name: None if name in unknown_buckets else amount for name, amount in totals.items()}
    whole = not (incomplete or unknown_buckets or unapplied or missing)
    known = value['fee'] is not None and value['refund'] is not None and 'EXPECTATION_UNKNOWN' not in reasons
    return dict(gross_order_vnd=gross if 'EXPECTATION_UNKNOWN' not in reasons else None,
                valid_fee_vnd=value['fee'], valid_refund_vnd=value['refund'],
                expected_net_vnd=gross - totals['fee'] - totals['refund'] if known else None,
                verified_received_vnd=value['received'], pending_vnd=value['pending'],
                outstanding_vnd=value['outstanding'], unverified_vnd=value['unverified'],
                confirmed_loss_vnd=None, customer_payable_vnd=customer_payable, excess_received_vnd=excess,
                unallocated_vnd=unapplied, unexplained=incomplete, is_complete=whole,
                reason_codes=sorted(reasons), breakdown=rows)
