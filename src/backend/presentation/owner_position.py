"""Owner aggregates. The reporting period never limits outstanding obligations."""
from collections import defaultdict
from datetime import timedelta

from backend.contracts.cases import cause_status, contested_refs
from backend.financial_intelligence.matching import CAPTURE_OK
from backend.financial_intelligence.model import Dim
from backend.financial_intelligence.owner_metrics import dashboard_amounts

from .plain import cause_name, partner_name


KINDS = {Dim.SHORTFALL: 'short', Dim.CUSTOMER_REFUND: 'refund', Dim.TRANSIT: 'transit'}
DETAIL = ('merchant_id', 'partner', 'channel', 'status', 'deadline', 'assignee', 'proposal_id', 'proposal_version',
          'payout_due', 'ordered_on', 'recheck_on')


def previous_period(bindings, start, cut):
    """Require coverage of both windows, including dates with no activity."""
    end = start - timedelta(days=1)
    begin = end - (cut - start)
    if not bindings:
        return None
    for _, ctx, _ in bindings:
        for source in ('sales_orders', 'payments', 'settlements', 'settlement_lines', 'bank_statement'):
            coverage = ctx.snapshot.coverage.get(source)
            if (not coverage or coverage.status != 'complete'
                    or not coverage.usable_window or not coverage.usable_window.covers(begin, cut)):
                return None
    total = dashboard_amounts(bindings, begin, end)['totals']
    return dict(start=begin.isoformat(), end=end.isoformat(),
                sales_vnd=total['sales_vnd'], received_vnd=total['received_vnd'])


def _settled(release, outcomes):
    """Only a fully evidenced outcome pinned to this release can close its exact obligations."""
    amounts = {item.obligation_id: item.amount_vnd for item in release.obligations
               if item.merchant_id == release.merchant_id and item.amount_vnd}
    settled = set()
    for event in outcomes:
        data = event['attributes']
        ids = set(data.get('obligation_ids') or ())
        if (event['merchant_id'] == release.merchant_id and data.get('release_id') == release.release_id
                and data.get('simulated') is False and data.get('evidence_refs')
                and data.get('remaining_vnd', 0) == 0 and ids and ids <= amounts.keys()
                and data.get('amount_vnd') == sum(amounts[key] for key in ids)):
            settled.update(ids)
    return settled


def _open_impacts(release, outcomes):
    """Use the dimension of each impact, never net cash excess as a customer's refund."""
    mid = release.merchant_id
    settled = _settled(release, outcomes)
    orders = {item.order_id: item for item in release.orders if item.merchant_id == mid}
    obligations = {key: item for item in release.obligations
                   if item.merchant_id == mid and item.status == 'open' and item.obligation_id not in settled
                   for key in item.impact_keys}
    impacts = {item.impact_key: item for item in release.impact_items
               if item.merchant_id == mid and item.dimension in KINDS and item.certainty == 'record_backed'
               and item.amount_vnd and item.amount_vnd > 0}
    contested = contested_refs(release)
    for finding in release.findings:
        order = orders.get(finding.scope_id)
        if (finding.scope_type != 'order' or finding.merchant_id != mid or not order
                or finding.verification_status != 'record_backed'
                or cause_status(finding, contested) != 'verified'):
            continue
        for key in finding.impact_keys:
            impact, obligation = impacts.get(key), obligations.get(key)
            if (impact and impact.order_id == order.order_id and obligation
                    and finding.finding_key in obligation.finding_keys
                    and (finding.is_exception or impact.dimension == Dim.TRANSIT)):
                yield order, finding, obligation, KINDS[impact.dimension], impact.amount_vnd


def _breakdown(buckets, fields):
    """Distinct orders at group level, even with multiple components or counterparties."""
    stores = []
    unique = set()
    for key, orders in buckets.items():
        unique.update((key[0], oid) for oid in orders)
        stores.append(dict(zip(fields, key), order_count=len(orders), amount_vnd=sum(orders.values())))
    stores.sort(key=lambda item: (-item['amount_vnd'], item['merchant_id']))
    return dict(stores=stores, order_count=len(unique), amount_vnd=sum(row['amount_vnd'] for row in stores))


def _shortfall_rails(ctx, release):
    """Group by the payment rail, not by the party that may owe the money."""
    links = {link.source.key: link.target.key for link in release.links
             if link.relation == 'payment->order' and link.status == 'confirmed'}
    attempts, captured = defaultdict(set), defaultdict(set)
    for row in ctx.snapshot.records('payments'):
        oid = links.get(row.key)
        if oid and row.merchant_id == release.merchant_id:
            rail = (row.get('method_code') or 'unknown', row.get('provider_code') or 'unknown')
            attempts[oid].add(rail)
            if row.get('status') in CAPTURE_OK:
                captured[oid].add(rail)
    # A failed attempt must not override a successful payment. Never split an
    # unresolved amount across multiple rails or attribute it to the first one.
    return {oid: next(iter(rails)) for oid, items in attempts.items()
            if len(rails := captured.get(oid) or items) == 1}


def cash_position(bindings, queues, outcomes, reviews=None):
    """Aggregate each money dimension separately. Only the public counts survive the projection."""
    stores, titles = [], {}
    schedule = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))
    groups = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))
    for entry, ctx, release in bindings:
        mid = entry['id']
        if release.merchant_id != mid or ctx.merchant_id != mid:
            raise PermissionError('cash position outside store scope')
        cases = {row['case_ref']['case_key']: row for row in queues.get(mid, ())
                 if row['case_ref']['merchant_id'] == mid and row['case_ref']['release_id'] == release.release_id
                 and row['release_id'] == release.release_id}
        totals = {kind: defaultdict(int) for kind in KINDS.values()}
        rails = _shortfall_rails(ctx, release)
        ordered = {record.key: day.date().isoformat() for record in ctx.snapshot.records('sales_orders')
                   if record.merchant_id == mid and (day := record.get('order_time'))}
        short_mix = defaultdict(lambda: defaultdict(int))
        for order, finding, obligation, kind, amount in _open_impacts(release, outcomes):
            oid = order.order_id
            totals[kind][oid] += amount
            if kind == 'transit':
                day = order.expected.expected_payout_date
                schedule[day.isoformat() if day else None][(mid,)][oid] += amount
                continue
            row = cases.get(oid, {})
            if kind == 'short':
                method, partner = rails.get(oid, ('unknown', 'unknown'))
                short_mix[method, partner, finding.code][oid] += amount
            party = partner_name(obligation.counterparty) if obligation.counterparty else None
            review = (reviews or {}).get((mid, oid), (None, None))
            due = order.expected.due_with_grace if finding.code in ('COD_NOT_REMITTED', 'SETTLEMENT_LATE') else None
            status = row.get('status')
            if status == 'resolved' and (row.get('outcome') or {}).get('simulated'):
                status = 'resolved_simulated'
            detail = (mid, party, order.channel_code, status, row.get('deadline'), row.get('assignee'),
                      *review, due.isoformat() if due else None, ordered.get(oid), row.get('recheck_on'))
            titles[finding.code] = cause_name(finding.code, ctx.policy.root_causes)
            groups[kind, finding.code][detail][oid] += amount
        breakdown = [dict(method=method, partner=partner, cause=code, title=titles[code],
                          amount_vnd=sum(items.values()), order_count=len(items))
                     for (method, partner, code), items in sorted(short_mix.items())]
        stores.append(dict(merchant_id=mid, short_mix=breakdown,
                           **{kind + '_vnd': sum(items.values()) for kind, items in totals.items()},
                           **{kind + '_count': len(items) for kind, items in totals.items()}))

    issues = [dict(kind=kind, cause=code, title=titles[code], **_breakdown(rows, DETAIL))
              for (kind, code), rows in groups.items()]
    issues.sort(key=lambda item: (item['kind'] != 'refund', -item['amount_vnd'], item['cause']))
    days = [dict(date=day, **_breakdown(schedule[day], ('merchant_id',)))
            for day in sorted(schedule, key=lambda day: (day is None, day))]
    amounts = {kind + suffix: sum(store[kind + suffix] for store in stores)
               for kind in KINDS.values() for suffix in ('_vnd', '_count')}
    return dict(**amounts, stores=stores, groups=issues, schedule=days)
