"""Compare one period at a time. Unknown costs are never treated as zero."""
from collections import defaultdict
from dataclasses import replace

from backend.common.canonical import digest
from backend.financial_intelligence.forecast import clock_time, expected_components, payout_dates, primary_capture


_REPLAY = 'same_orders_contract_replay'
_TERMS = ('percent_bps', 'fixed_fee_vnd', 'payment_fee_bps', 'commission_bps', 'withholding_bps',
          'sla_business_days', 'cutoff_hour')


def _documented_contracts(ctx):
    """Never price a missing fee as zero or treat a public reference as a merchant agreement."""
    records = {}
    for row in ctx.snapshot.reference_inputs.get('merchant_provider_contracts', ()):
        if row.merchant_id == ctx.merchant_id:
            key = row.get('contract_id')
            records[key] = row if key not in records else None
    complete = {}
    for term in ctx.policy.contracts:
        row = records.get(term.contract_id)
        if (row and all(type(row.get(k)) is int and row.get(k) >= 0 for k in _TERMS)
                and all(row.get(k) == value for k, value in vars(term).items())):
            complete[term.contract_id] = term
    return complete


def price_switches(ctx, release, index, segments):
    """Replay the same ordinary transactions under other same-method merchant contracts."""
    groups = defaultdict(list)
    complete = _documented_contracts(ctx)
    for state in release.orders:
        if state.merchant_id != ctx.merchant_id:
            continue
        facts = state.expected
        pay, ok = primary_capture(index, state.order_id)
        order = index.orders[state.order_id]
        if (not order.get('order_time') or order.get('order_time').date() > ctx.as_of_date
                or len(ok) != 1 or (facts.contractual_net_vnd or 0) <= 0 or facts.assumptions
                or (facts.paid_amount_vnd or 0) <= 0 or not facts.expected_payout_date
                or facts.contract_id not in complete or not facts.components or state.customer_refund_gross_vnd
                or order.get('cancelled_at') or order.get('fulfillment_status') == 'cancelled'
                or any(r.get('status') == 'completed' for r in index.refunds_by_order.get(state.order_id, ()))):
            continue
        groups[state.channel_code, pay.get('method_code'), pay.get('provider_code')].append((order, pay, facts))
    for segment in segments:
        segment.pop('switches', None)
        channel, method, partner = (segment[k] for k in ('channel', 'method', 'partner'))
        orders = groups[channel, method, partner]
        ordinary = segment.get('ordinary_payouts', {})
        if (method in {'CASH', 'ESCROW', 'unknown'} or partner == 'unknown' or not orders
                or len(orders) != ordinary.get('count')
                or sum(f.paid_amount_vnd for _, _, f in orders) != ordinary.get('base_vnd')
                or -sum(f.components['payment_fee'] for _, _, f in orders) != ordinary.get('fee_vnd')):
            continue
        providers = {c.provider_code for c in ctx.policy.contracts if c.method_code == method
                     and c.merchant_id == ctx.merchant_id and complete.get(c.contract_id) == c} - {partner}
        for other in sorted(providers):
            saving = fee = earlier = later = 0
            terms = set()
            for order, pay, facts in orders:
                stamp = clock_time(order, pay)[0]
                if not stamp or stamp.date() > ctx.as_of_date:
                    break
                resolved = ctx.policy.resolve(ctx.merchant_id, other, method, stamp.date())
                terms_for_day = [c for c in resolved.candidates if method != 'CARD' or c.rail_code == facts.rail_code]
                if (resolved.status != 'resolved' or len(terms_for_day) != 1
                        or complete.get(terms_for_day[0].contract_id) != terms_for_day[0]):
                    break
                term = terms_for_day[0]
                target = replace(pay, fields={**pay.fields, 'provider_code': other})
                deadline = payout_dates(ctx.policy, target, term, stamp)[0]
                earlier += deadline < facts.expected_payout_date
                later += deadline > facts.expected_payout_date
                terms.update((facts.contract_id, term.contract_id))
                components = expected_components(order, term, facts.paid_amount_vnd)
                fee -= components['payment_fee']
                saving += sum(components.values()) - facts.contractual_net_vnd
            else:
                segment.setdefault('switches', []).append(dict(
                    from_partner=partner, to_partner=other, method=method, pricing_basis=_REPLAY,
                    from_fee_vnd=ordinary['fee_vnd'], to_fee_vnd=fee, base_vnd=ordinary['base_vnd'],
                    earlier_orders=earlier, later_orders=later, same_day_orders=len(orders) - earlier - later,
                    count=len(orders), contract_ids=sorted(terms), saving_vnd=saving))


def fee_comparisons(summary, focus) -> dict[str, dict]:
    """Bind an optional display reference to a specific multi-order fee comparison."""
    if not isinstance(summary, dict) or not isinstance(focus, dict):
        return {}
    method, partner = focus.get('method'), focus.get('partner')
    if not method or not partner or method in ('CASH', 'ESCROW', 'unknown') or partner == 'unknown':
        return {}
    comparisons = {}
    for row in summary.get('switches') or ():
        if (not isinstance(row, dict) or row.get('pricing_basis') != _REPLAY
                or row.get('method') != method or row.get('from_partner') != partner):
            continue
        other, count = row.get('to_partner'), row.get('count')
        fees = row.get('from_fee_vnd'), row.get('to_fee_vnd')
        if (not isinstance(other, str) or not other.strip() or other in (partner, 'unknown')
                or type(count) is not int or count < 2 or any(type(n) is not int or n < 0 for n in fees)):
            continue
        values = dict(from_partner=partner, to_partner=other, method=method, count=count,
                      from_fee_vnd=fees[0], to_fee_vnd=fees[1], pricing_basis=_REPLAY,
                      source='Hợp đồng thanh toán của cửa hàng')
        comparisons['fee_' + digest(values)[:12]] = values
    return comparisons


def best_switch(segments):
    # A single order or a slower schedule is evidence only, not a basis for a channel switch.
    eligible = (s for row in segments for s in row.get('switches', ())
                if s.get('later_orders') == 0 and s.get('count', 0) >= 2)
    return max(eligible, default=None,
               key=lambda s: (s['saving_vnd'], s['count'], s['method'], s['from_partner'], s['to_partner']))


def alternatives(segments, context, release_id=None):
    """Incremental contributions over this release's window, subject to the owner's constraints."""
    inputs = context.get('economics', {})
    if not release_id or inputs.get('release_id') != release_id:
        inputs = {}
    rejected = context.get('rejected_decisions', [])
    switch = best_switch(segments)
    clear = all(row.get('transit_vnd') == row.get('exposure_unknown_orders') == 0
                and row['metrics']['exception_rate']['numerator'] == 0
                and all(row['metrics'][k]['value'] == 0 for k in ('open_shortfall_vnd', 'open_excess_vnd'))
                and row['method'] != 'unknown' for row in segments)
    results = []

    def compare(key, gross, cost, allow=None, **requirements):
        net = gross - cost if type(gross) is int and type(cost) is int else None
        if allow:
            requirements[allow] = context.get(allow)
        requirements['not_rejected'] = key not in rejected
        eligible = (all(v is True for v in requirements.values())
                    and (key == 'keep' or (net is not None and net > 0)))
        results.append(dict(decision=key, owner_decides=True, eligible=bool(eligible), benefit_vnd=gross,
                            cost_vnd=cost, net_benefit_vnd=net, requirements=requirements,
                            basis='current_setup' if key == 'keep' else 'owner_scenario' if net is not None else 'incomplete'))

    compare('keep', 0, 0)
    compare('change_provider', switch and switch['saving_vnd'], inputs.get('switching_cost_vnd'),
            'allow_provider_change', equivalent_service=inputs.get('equivalent_service'),
            contract_replay_without_delay=switch is not None)
    if switch:
        results[-1].update({k: v for k, v in switch.items() if k != 'contract_ids'})
    compare('add', inputs.get('incremental_margin_vnd'), inputs.get('added_cost_vnd'),
            'allow_new_channel', unmet_demand_confirmed=inputs.get('unmet_demand_confirmed'))
    compare('drop', inputs.get('avoidable_cost_vnd'), inputs.get('lost_margin_and_exit_cost_vnd'),
            'allow_drop', no_open_items=clear, replacement_confirmed=context.get('replacement_confirmed'),
            exit_clear=inputs.get('exit_clear'))
    return results
