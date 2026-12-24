"""Read-only owner projections from the same cohorts as the released channel baseline."""
from collections import defaultdict
from dataclasses import dataclass, field

from .actuals import COMPONENT_TYPES, order_actuals
from .analytics import _capture_rail, _ordinary_payout, _receipt_events
from .forecast import primary_capture
from .matching import build_index
from .model import Finding


def _event(index, finding, component, partner):
    """Count one unambiguous source per finding, deduplicated across orders like C07."""
    oid, code = finding.scope_id, finding.code
    if code == 'TRANSFER_UNMATCHED':
        rows, source = index.transfers_by_order.get(oid, ()), 'bank_statement'
    elif code == 'CHARGEBACK':
        rows, source = index.debits_by_order.get(oid, ()), 'bank_statement'
    elif code == 'COD_NOT_REMITTED':
        rows, source = index.shipments_by_order.get(oid, ()), 'cod_shipments'
    else:
        rows, source = index.lines_by_order.get(oid, ()), 'settlement_lines'
    keys = {ref for ref in finding.evidence if ref.startswith(source + ':')}
    matched = {f'{source}:{row.key}': row for row in rows if f'{source}:{row.key}' in keys}
    if matched.keys() != keys:
        return None
    if source == 'settlement_lines':
        # A refund can be in a different batch from the sale on the same order.
        # Attribute the discrepancy to the affected component only.
        lines = [row for row in matched.values()
                 if component not in COMPONENT_TYPES or row.get('line_type') == component]
        if any(row.get('provider_code') != partner for row in lines):
            return None
        refs = {row.get('settlement_id') for row in lines}
    else:
        if source == 'cod_shipments' and any(row.get('carrier') != partner for row in matched.values()):
            return None
        refs = {row.key for row in matched.values()}
    return next(iter(refs)) if len(refs) == 1 else None


_EVENT_UNITS = {'TRANSFER_UNMATCHED': 'dòng ghi có', 'CHARGEBACK': 'dòng ghi nợ', 'COD_NOT_REMITTED': 'vận đơn'}


@dataclass
class _Cause:
    """A shared ledger for C07 and the owner projection. IDs stay internal."""
    code: str
    dimension: str
    amount_vnd: int = 0
    findings: dict[str, Finding] = field(default_factory=dict)
    orders: set[str] = field(default_factory=set)
    events: set[str] = field(default_factory=set)
    ambiguous: bool = False

    def summary(self):
        return dict(code=self.code, dimension=self.dimension, amount_vnd=self.amount_vnd,
                    affected=len(self.orders), events=len(self.events),
                    event_unit=_EVENT_UNITS.get(self.code, 'lô đối soát'))

    @property
    def batch_ids(self):
        return sorted(self.events) if self.code not in _EVENT_UNITS else []


def _causes(index, orders, findings, impacts, partner):
    # A financial impact belongs to a single order and dimension. Never copy a
    # batch total onto its members or assign the same money to competing causes.
    linked = defaultdict(dict)
    for order in orders:
        for key in order.finding_keys:
            finding = findings.get(key)
            if not finding or finding.scope_id != order.order_id:
                continue
            for ref in finding.impact_keys:
                leg = impacts.get(ref)
                if leg and leg.order_id == order.order_id:
                    linked[ref][finding.code] = finding

    causes = {}
    for ref, candidates in linked.items():
        if len(candidates) != 1:
            continue
        finding = next(iter(candidates.values()))
        leg = impacts[ref]
        group = finding.code, leg.dimension.value
        cause = causes.setdefault(group, _Cause(*group))
        cause.amount_vnd += abs(leg.amount_vnd)
        cause.orders.add(finding.scope_id)
        cause.findings[finding.finding_key] = finding
        event = _event(index, finding, leg.component, partner)
        if event:
            cause.events.add(event)
        else:
            cause.ambiguous = True
    return sorted(causes.values(), key=lambda c: (-c.amount_vnd, -len(c.orders), c.code, c.dimension))


def rail_causes(index, release, as_of):
    """Resolve one merchant's orders and record-backed impacts once per payment cohort."""
    mid = index.merchant_id
    findings = {f.finding_key: f for f in release.findings if f.is_exception and f.scope_type == 'order'
                and f.merchant_id == mid and f.verification_status == 'record_backed' and f.evidence}
    impacts = {i.impact_key: i for i in release.impact_items if i.certainty == 'record_backed'
               and i.merchant_id == mid and i.order_id and i.amount_vnd and i.refs}
    cohorts = defaultdict(list)
    for order in release.orders:
        if order.merchant_id != mid:
            continue
        day = index.orders[order.order_id].get('order_time')
        if day and day.date() <= as_of:
            payment, captures = primary_capture(index, order.order_id)
            partner, method = _capture_rail(captures or ([payment] if payment else []))
            cohorts[order.channel_code or 'unknown', partner or 'unknown', method or 'unknown'].append(order)
    return {key: (orders, _causes(index, orders, findings, impacts, key[1]) if 'unknown' not in key else [])
            for key, orders in cohorts.items()}


def _late_event(index, actual, first):
    # Do not turn several allocations from a single late batch into separate incidents.
    candidates = {('bank', row.key) for row in actual.transfer_credits
                  if row.get('booking_date') == first and row.get('amount_vnd') > 0}
    for line in actual.received_lines:
        sid = line.get('settlement_id')
        if sid in index.netted_settlements:
            continue
        if any(row.get('booking_date') == first and row.get('amount_vnd') > 0
               for row in index.bank_by_settlement[sid]):
            candidates.add(('batch', sid))
    return next(iter(candidates)) if len(candidates) == 1 else None


def _timing(index, orders, release, as_of, sla):
    # The released SLA measures full coverage. The first positive credit can be
    # timely even when coverage is partial. An absent record needs full coverage.
    due = sla.get('denominator')
    timing = dict(due_orders=due, full_on_time_orders=sla.get('numerator'),
                  first_on_time_orders=None, first_late_orders=None, no_receipt_orders=None, late_events=None)
    if not index or not due or not all(release.capabilities.get(k, {}).get('available')
                                      for k in ('settlement_components', 'bank_receipt', 'payout_absence')):
        return timing
    on_time = late = missing = 0
    late_events = set()
    for state in orders:
        deadline = state.expected.expected_payout_date
        if not deadline or deadline > as_of:
            continue
        actual = order_actuals(index, state.order_id, money_evidence_usable=True)
        if not _ordinary_payout(index.orders[state.order_id], state, actual):
            continue
        if state.attributed_receipt_vnd is None or actual.attributed_receipt_vnd is None:
            return timing
        _, days = _receipt_events(index, actual, as_of)
        first = min(days, default=None)
        if first is None:
            if state.verification != 'record_backed':
                return timing
            missing += 1
        elif first <= deadline:
            on_time += 1
        else:
            late += 1
            event = _late_event(index, actual, first)
            if event:
                late_events.add(event)
    if on_time + late + missing == due:
        timing.update(first_on_time_orders=on_time, first_late_orders=late, no_receipt_orders=missing,
                      late_events=len(late_events))
    return timing


def bound_index(release, ctx):
    """The matching index of this release, or None without a context. Refuse any other shop, cut or policy."""
    if ctx is None:
        return None
    mid = ctx.merchant_id
    if (release.merchant_id != mid or ctx.policy.merchant_id != mid
            or release.input_versions.get('snapshot_digest') != ctx.snapshot.snapshot_digest):
        raise PermissionError('channel data outside merchant scope')
    if (release.as_of != ctx.as_of.isoformat() or release.input_versions.get('policy_id') != ctx.policy.policy_id
            or release.input_versions.get('engine_version') != ctx.engine_version):
        raise ValueError('channel data does not match the evaluation context')
    return build_index(ctx.snapshot, frozenset(c.provider_code for c in ctx.policy.contracts), ctx.engine_config)


def _excluded(order, state, actual):
    """Why an order stays out of the full receipt rate. None keeps it in, by the same test as the rate itself."""
    if _ordinary_payout(order, state, actual):
        return None
    captures = actual.ok_captures
    if order.get('cancelled_at') or order.get('fulfillment_status') == 'cancelled':
        return 'cancelled'
    if any(p.get('method_code') == 'CASH' for p in captures):
        return 'cash'
    if any(p.get('status') == 'partial' for p in actual.captures):
        return 'partial_payment'
    if not captures:
        return 'no_valid_payment'
    if len(captures) > 1 and len(captures) != len(state.expected.capture_schedule):
        return 'charged_twice'
    return 'refund' if state.customer_refund_gross_vnd or actual.refunds_completed else 'no_amount_due'


def _fully_matched(state, findings):
    """Money, books and what the shop owes the customer all agree. Waiting or unread orders do not count yet."""
    return (state.money_state == 'received' and state.books_state == 'consistent' and state.verification == 'record_backed'
            and not state.customer_refund_gross_vnd and all(key in findings and not findings[key].is_exception
                                                           for key in state.finding_keys))


def channel_matching(release, index, as_of):
    """R10: each channel's full match rate over every order, and the orders the full receipt rate leaves out."""
    findings = {f.finding_key: f for f in release.findings}
    channels = defaultdict(lambda: dict(matched=0, total=0, excluded=[], unmatched=[]))
    for state in sorted(release.orders, key=lambda row: row.order_id):
        order = index.orders[state.order_id]
        if order.get('order_time') is None or order.get('order_time').date() > as_of:
            continue
        row = channels[state.channel_code or 'unknown']
        row['total'] += 1
        if _fully_matched(state, findings):
            row['matched'] += 1
        else:
            row['unmatched'].append(state.order_id)
        reason = _excluded(order, state, order_actuals(index, state.order_id, money_evidence_usable=True))
        if reason:
            row['excluded'].append(dict(order_id=state.order_id, reason=reason))
    return dict(channels)


def rail_evidence(release, ctx, index=None):
    """Yield each baseline segment with aggregate evidence only; keep all source IDs private."""
    cohorts = {}
    index = index or bound_index(release, ctx)
    as_of = ctx.as_of_date if ctx is not None else None
    if index is not None:
        cohorts = rail_causes(index, release, as_of)

    for row in release.metrics['channel_baseline']['segments']:
        key = row['channel'], row.get('partner'), row.get('method')
        orders, groups = cohorts.get(key, ((), ()))
        days = [index.orders[o.order_id].get('order_time').date().isoformat() for o in orders]
        causes = [group.summary() for group in groups]
        yield row, dict(start=min(days, default=None), end=max(days, default=None), causes=causes,
                        timing=_timing(index, orders, release, as_of, row['metrics'].get('sla_on_time_rate', {})))
