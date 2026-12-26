"""Cross-check the payment behind a settlement line. Never assign a payment by value."""
from collections import defaultdict
from .matching import CAPTURE_OK
from .reconciliation import resolve_reference
from backend.common.canonical import to_plain


def check(snapshot, rows, rules, as_of):
    payments, orders, blocked = defaultdict(list), defaultdict(dict), defaultdict(list)
    for order in snapshot.records('sales_orders'):
        orders[order.get('channel_code')][order.key] = order.get('channel_order_ref')
    for payment in snapshot.records('payments'):
        payments[payment.get('provider_code'),payment.get('provider_txn_id')].append(payment)
    for line in rows:
        if line.get('line_type')!='sale':
            continue
        provider = line.get('provider')
        charge = line.get('charge_id')
        group = payments[provider,charge] if charge and provider else ()
        issues = set()
        if not charge:
            issues.add('missing_charge_id')
        elif len(group)!=1:
            issues.add('payment_identity')
        for payment in group:
            if payment.get('status') not in CAPTURE_OK:
                issues.add('payment_status')
            channel = payment.get('channel_code')
            targets = orders.get(channel,{}) if channel else {}
            active = [r for r in rules if r.get('provider')==provider]
            at = payment.get('completed_at') or payment.get('initiated_at')
            if not at:
                issues.add('payment_time')
                continue
            source = dict(shop_id=snapshot.merchant_id,source_account=line['source_account'],
                          source_id='payments',reference=payment.get('provider_order_ref'),at=to_plain(at))
            resolved = resolve_reference(source,targets,as_of,active)
            declared = payment.get('order_id')
            if (not resolved['target'] or declared and resolved['target']!=declared
                    or line.get('order_ref') and targets[resolved['target']]!=line['order_ref']):
                issues.add('order_conflict')
        if issues:
            blocked[line['settlement_id']].append(dict(reason='order_conflict',row_id=line['row_id'],
                checks=sorted(issues), payment_ids=sorted(p.key for p in group)))
    return dict(blocked)
