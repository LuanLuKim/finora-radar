"""Read C02 allocation links for a handoff without treating a partner message as payment."""
from __future__ import annotations

from datetime import date

from backend.common.canonical import digest


def progress_groups(ctx, release, case, plan):
    """Scope order lines to the handed-off order, batch inquiries to their one settlement."""
    mid, ref = release.merchant_id, case['case_ref']
    if (not release.may_activate or ref['merchant_id'] != mid or ctx.merchant_id != mid
            or ctx.snapshot.snapshot_digest != release.input_versions['snapshot_digest']):
        raise ValueError('progress evidence outside release')
    key = ref['case_key']
    orders = set(case['order_ids'])
    batch = key.removeprefix('BATCH-') if key.startswith('BATCH-') else None
    partner = (plan.get('responsible_party') if plan.get('action_kind') == 'claim' else
               (case.get('batch_origin') or {}).get('responsible_party'))
    refund_payments = {row['payment_id'] for row in plan.get('refund_allocations', ())
                       if row['remaining_vnd'] > 0} if plan.get('action_kind') == 'refund' else set()
    charge_lines = {str(link.source) for link in release.links if link.status == 'confirmed'
                    and link.relation == 'line->payment' and link.target.key in refund_payments}
    conflicts = {str(link.source) for link in release.links if link.status == 'conflict'}
    records = {f'{table}:{r.key}': r for table in ('settlements', 'settlement_lines', 'bank_statement')
               for r in ctx.snapshot.records(table) if r.merchant_id == mid}
    groups = {}
    for item in release.allocations:
        if item.layer not in {'settlement->order', 'settlement->period'}:
            continue
        line = records.get(str(item.source))
        if not line or line.get('amount_vnd') != item.amount_vnd or str(item.source) in conflicts:
            continue
        sid = line.get('settlement_id')
        header = records.get(f'settlements:{sid}')
        if (not header or header.get('provider_code') != line.get('provider_code')
                or partner and header.get('provider_code') != partner
                or refund_payments and str(item.source) not in charge_lines):
            continue
        if batch:
            if batch != sid:
                continue
        elif not item.target or item.target.key not in orders:
            continue
        group = groups.setdefault(sid, dict(batch_ref=f'settlements:{sid}', lines=[], credits=[]))
        group['lines'].append(dict(ref=str(item.source), order_id=item.target.key if item.target else None,
                                   amount_vnd=item.amount_vnd))
    for item in release.allocations:
        if not item.target or type(item.amount_vnd) is not int or item.amount_vnd <= 0:
            continue
        if item.layer == 'bank->settlement' and item.target.key in groups:
            group = groups[item.target.key]
        elif not (batch or partner or refund_payments) and item.layer == 'bank->order' and item.target.key in orders:
            group = groups.setdefault(None, dict(batch_ref=None, lines=[], credits=[]))
        else:
            continue
        bank = records.get(str(item.source))
        shared = item.layer == 'bank->order'                  # one transfer may pay several orders
        if (bank and (bank.get('amount_vnd') == item.amount_vnd or shared and bank.get('amount_vnd') > item.amount_vnd) and type(bank.get('booking_date')) is date
                and bank.get('booking_date') <= ctx.as_of_date):
            group['credits'].append(dict(ref=str(item.source), amount_vnd=item.amount_vnd,
                                         booking_date=bank.get('booking_date').isoformat()))
    return list(groups.values())


def group_refs(groups):
    for group in groups:
        if group['batch_ref']:
            yield group['batch_ref']
        for item in (*group['lines'], *group['credits']):
            yield item['ref']


def selected_groups(groups, selected):
    """Keep other payouts and other top-ups separate when a specific credit was selected."""
    if selected is None:
        return groups
    return [dict(group, credits=[credit]) for group in groups for credit in group['credits']
            if credit['ref'] == selected]


def binding_digest(ctx, groups):
    refs = set(group_refs(groups))
    return digest([groups, sorted((r.collection, r.key, r.revision, r.ref.artifact_sha256)
                                  for table in ('settlement_lines', 'settlements', 'bank_statement')
                                  for r in ctx.snapshot.records(table) if r.merchant_id == ctx.merchant_id
                                  and f'{table}:{r.key}' in refs)])


def attach_progress(ctx, release, case):
    """Preserve the original references and show later evidence only for this handoff."""
    plan = case['proposal'] or {}
    handoff = case.get('handoff')
    if (not handoff or handoff['proposal_version'] != case.get('proposal_version')
            or handoff['case_key'] != case['case_ref']['case_key'] or handoff['proposal_id'] != plan.get('proposal_id')):
        for row in case['progress']:
            row['link_state'] = 'prior_handoff'
        return
    groups = progress_groups(ctx, release, case, plan)
    case['progress_sources'] = dict(release_id=release.release_id, groups=groups)
    if plan.get('action_kind') == 'refund':
        payments = {part['payment_id'] for part in plan.get('refund_allocations', ()) if part['remaining_vnd'] > 0}
        case['progress_sources']['refund_refs'] = sorted(str(link.source) for link in release.links
            if link.status == 'confirmed' and link.relation == 'refund->payment' and link.target.key in payments)
    for row in case['progress']:
        if row.get('handoff_id') != case['handoff_id']:
            row['link_state'] = 'prior_handoff'
            continue
        selected = row.get('credit_ref')
        linked = selected_groups(groups, selected)
        if selected and (len(linked) != 1 or binding_digest(ctx, linked) != row.get('binding_digest')):
            row['link_state'] = 'changed'
            continue
        row.update(link_state='selected' if selected else 'case', source_refs=list(group_refs(linked)))
