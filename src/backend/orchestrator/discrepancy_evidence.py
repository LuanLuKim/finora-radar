"""Turn a scoped cash-flow bridge into evidence. Unknown amounts stay outside the sum."""
from collections.abc import Collection
from dataclasses import asdict, replace

from backend.common.canonical import digest
from backend.financial_intelligence.assurance import build_cashflow
from backend.investigation import discrepancy

from .assurance import _fields, _settlements

CAUSES = {'fee': 'FEE', 'refund': 'REFUND', 'pending': 'NOT_DUE', 'outstanding': 'PARTNER_OWES'}


def inspect_release(ctx, release, order_ids: Collection[str], basis: str):
    if ctx.merchant_id != release.merchant_id:
        raise PermissionError('Sai cửa hàng.')
    if basis not in ('gross', 'net'):
        raise ValueError('basis phải là gross hoặc net.')
    if not order_ids:
        return [], [], []
    flow = build_cashflow(release, order_ids=order_ids, refunds=_fields(ctx, 'refunds'),
                          settlements=_settlements(ctx), as_of=ctx.as_of)
    events, leads = [], []
    for row in flow['breakdown']:
        bucket, amount = row['bucket'], row['amount_vnd']
        if bucket == 'unverified' or amount is None or bucket == 'unexplained':
            leads.append(row)
            continue
        if not amount or bucket not in CAUSES or (bucket == 'fee' and basis == 'net'):
            continue
        cause = 'COD_NOT_REMITTED' if row['reason'] == 'COD_NOT_REMITTED' else CAUSES[bucket]
        evidence, order = tuple(sorted(row['evidence_ids'])), row['order_id']
        if not evidence:
            leads.append(row)
            continue
        key = digest([cause, order, row['reason'], evidence])
        events.append(discrepancy.Event(key, 'assert', cause, amount, 'ENGINE', release.as_of,
                                        release.as_of, covers=key, order_id=order, evidence_ids=evidence))
    for residual in flow['unexplained']:
        order = residual['order_id']
        refs = {ref for row in flow['breakdown'] if row['order_id'] == order for ref in row['evidence_ids']}
        leads.append(dict(residual, bucket='unexplained', reason='UNEXPLAINED_RESIDUAL', evidence_ids=sorted(refs)))
    return events, leads, sorted(set(order_ids) - {order.order_id for order in release.orders})


def from_release(ctx, release, order_ids: Collection[str], basis: str) -> list[discrepancy.Event]:
    return inspect_release(ctx, release, order_ids, basis)[0]


def refresh(state, rows, change, data):
    """Diff the last engine snapshot only. Never withdraw an uploaded document."""
    release = state['release']
    claims, leads, missing = inspect_release(state['ctx'], release, data['order_ids'], data['basis'])
    prior = next((r['engine'] for r in reversed(rows) if 'engine' in r), {})
    old = {e['covers']: e for e in prior.get('claims', [])}
    used = {e['event_id'] for r in rows for e in r.get('events', [])}
    resolved = {r['resolution']['event_digest'] for r in rows if 'resolution' in r}
    kept, events = [], []
    for event in claims:
        previous = old.get(event.covers)
        if previous and previous['amount_vnd'] == event.amount_vnd:
            kept.append(old.pop(event.covers))
            continue
        if event.event_id in used:
            # A correction or reinstatement must not resurrect a withdrawn event identity.
            event = replace(event, event_id=digest([event.event_id, release.release_id, len(rows)]))
        claim = asdict(replace(event, received_at=change['at']))
        kept.append(claim)
        events.append(claim)
    for e in old.values():
        if digest(e) in resolved:
            continue
        key = digest(['withdraw', e['event_id'], release.release_id])
        events.append(asdict(discrepancy.Event(key, 'withdraw', '', 0, 'ENGINE', release.as_of, change['at'],
                                               refers=e['event_id'], order_id=e['order_id'], evidence_ids=e['evidence_ids'])))
    change['engine'] = dict(release_id=release.release_id, claims=kept, open_leads=leads, missing_order_ids=missing)
    change['events'] = events
