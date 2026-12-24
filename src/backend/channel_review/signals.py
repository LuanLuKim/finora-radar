"""Join released findings to C02 cohorts. Only repeated, traceable issues warrant a trial."""
from backend.financial_intelligence.forecast import primary_capture
from backend.financial_intelligence.matching import build_index
from backend.financial_intelligence.model import Dim
from backend.financial_intelligence.rail_evidence import _timing, rail_causes
from .economics import price_switches


_DIMENSIONS = {
    'SHIPPING_OMITTED': Dim.SHORTFALL,
    'PAYOUT_NETTING': Dim.SHORTFALL,
    'COD_NOT_REMITTED': Dim.SHORTFALL,
    'CHARGEBACK': Dim.SHORTFALL,
    'TRANSFER_UNMATCHED': Dim.UNAPPLIED,
    'FEE_NOT_ACCRUED': Dim.ACCOUNTING,
    'COMMISSION_NOT_ACCRUED': Dim.ACCOUNTING,
    'WITHHOLDING_NOT_ACCRUED': Dim.ACCOUNTING,
    'STALE_FEE_SCHEDULE': Dim.ACCOUNTING,
    'PLATFORM_SUBSIDY_MISSING': Dim.ACCOUNTING,
    'REFUND_NOT_SYNCED': Dim.ACCOUNTING,
}


def _paid_in_full(index, oid):
    # C02 resolves replays and counts carrier collections as captures. The
    # forecast can exclude excess charges, so compare the actual total here.
    _, captures = primary_capture(index, oid)
    amounts = [p.get('amount_vnd') for p in captures]
    return bool(amounts and all(type(n) is int and n > 0 for n in amounts)
                and sum(amounts) == index.orders[oid].get('customer_payable_vnd'))


def _review_on(ctx, method, partner):
    """When a payment taken on the next business day has had its full contract cycle and grace period."""
    policy = ctx.policy
    start = policy.calendar.next_business_day(ctx.as_of_date)
    terms = [term.sla_business_days for term in policy.resolve(ctx.merchant_id, partner, method, start).candidates]
    if method == 'COD' and partner != 'unknown':
        terms = [policy.cod_sla_business_days]
    if not terms:
        return None
    return policy.calendar.add_business_days(start, max(terms) + (policy.grace(partner, method) or 0)).isoformat()


def attach_signals(ctx, release, segments):
    """Enrich a private baseline copy. A single batch is one incident across all its orders."""
    index = build_index(ctx.snapshot, frozenset(c.provider_code for c in ctx.policy.contracts), ctx.engine_config)
    price_switches(ctx, release, index, segments)
    cohorts = rail_causes(index, release, ctx.as_of_date)
    obligations = {o.obligation_id: o.kind for o in release.obligations if o.merchant_id == ctx.merchant_id}
    for segment in segments:
        key = segment['channel'], segment['partner'], segment['method']
        orders, causes = cohorts.get(key, ((), ()))
        total = segment['metrics']['order_count']['value']
        segment.pop('signal', None)
        segment['signals'] = []
        segment['causes'] = [c.summary() for c in causes]
        segment['timing'] = _timing(index, orders, release, ctx.as_of_date,
                                    segment['metrics'].get('sla_on_time_rate', {}))
        segment['review_on'] = _review_on(ctx, segment['method'], segment['partner'])
        if len(orders) != total:
            continue
        eligible = [c for c in causes if c.dimension == _DIMENSIONS.get(c.code) and not c.ambiguous
                    and 2 <= len(c.orders) < total and len(c.events) >= 2]
        for cause in sorted(eligible, key=lambda c: (-len(c.events), -len(c.orders), c.code)):
            rows = cause.findings.values()
            diagnosis = dict(
                observations=sorted({f.summary for f in rows}),
                stages=sorted({f.loss_stage for f in rows if f.loss_stage}),
                records=sorted({ref.split(':', 1)[0] for f in rows for ref in f.evidence if ':' in ref}),
                obligations=sorted({obligations[k] for f in rows for k in f.obligation_ids if k in obligations}),
                customer_payments_matching_order_total=sum(_paid_in_full(index, oid) for oid in cause.orders))
            segment['signals'].append(dict(**cause.summary(), diagnosis=diagnosis, total=total,
                                           other_orders=total - len(cause.orders), batch_ids=cause.batch_ids,
                                           order_refs=sorted(cause.orders)))
        if segment['signals']:
            segment['signal'] = segment['signals'][0]


def channel_summary(segments):
    """Project one channel without order references or assumptions about missing observations."""
    if len({row['channel'] for row in segments}) > 1:
        raise ValueError('channel summary cannot combine unrelated channels')
    partners, switches = [], []
    for row in segments:
        metrics = row['metrics']
        fee = metrics.get('effective_fee_bps', {})
        known_fee = bool(fee.get('sample_size') and fee.get('denominator'))
        partners.append(dict(
            partner=row['partner'], method=row['method'], order_count=metrics['order_count']['value'],
            sales_revenue_vnd=metrics['sales_revenue_vnd']['value'],
            exception_orders=metrics['exception_rate']['numerator'],
            causes=[dict(c) for c in row.get('causes', ())], timing=dict(row.get('timing', {})),
            observed_fee_vnd=fee.get('numerator') if known_fee else None,
            observed_fee_base_vnd=fee.get('denominator') if known_fee else None,
            effective_fee_bps=fee.get('value') if known_fee else None, fee_sample_size=fee.get('sample_size'),
            open_shortfall_vnd=metrics.get('open_shortfall_vnd', {}).get('value'),
            open_excess_vnd=metrics.get('open_excess_vnd', {}).get('value'),
            exposure_unknown_orders=row.get('exposure_unknown_orders')))
        for switch in row.get('switches', ()):
            switches.append({k: switch[k] for k in (
                'method', 'from_partner', 'to_partner', 'count', 'pricing_basis', 'base_vnd', 'from_fee_vnd', 'to_fee_vnd',
                'saving_vnd', 'earlier_orders', 'later_orders', 'same_day_orders') if k in switch})

    # A single order may have several causes or both a gross and a net impact.
    # Only C02's order-level exception numerator is additive across disjoint rails.
    def total(field):
        values = [p[field] for p in partners]
        return sum(values) if values and all(type(n) is int for n in values) else None

    return dict(order_count=total('order_count'), sales_revenue_vnd=total('sales_revenue_vnd'),
                exception_orders=total('exception_orders'), partners=partners, switches=switches)


def trial(signal):
    """The observation a process trial is measured against."""
    return {k: signal[k] for k in ('code', 'event_unit', 'events', 'affected', 'total', 'other_orders',
                                   'dimension', 'amount_vnd', 'batch_ids', 'order_refs') if k in signal}
