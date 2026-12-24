"""Find COD payout leads locally. No candidate assigns bank money to an order."""
from __future__ import annotations

from collections import defaultdict


def reported_remittance(record):
    return record.collection == 'cod_shipments' and (
        bool(record.get('remitted_at')) or record.get('remittance_status') == 'remitted')


def _keys(values):
    return {v.strip().upper() for v in values if isinstance(v, str) and len(v.strip()) >= 4
            and v.strip().upper() not in ('NULL', 'NONE', 'UNKNOWN', 'N/A', 'MISSING')}


def _keyed(record, *names):
    return _keys([*record.tokens, *(record.get(k) for k in names)])


def scan_cod(ctx, release, finding):
    """Read only the case's merchant at the current cut. Return document IDs, never narrative or account numbers."""
    mid, oid, net = ctx.merchant_id, finding.scope_id, finding.exposure_vnd

    def rows(name):
        return (r for r in ctx.snapshot.records(name) if r.merchant_id == mid)

    shipments = [r for r in rows('cod_shipments') if r.get('order_id') == oid]
    carriers = {r.get('carrier') for r in shipments if r.get('carrier')}
    reported = [r for r in shipments if reported_remittance(r)]
    payment = [r for r in rows('payments') if r.get('order_id') == oid and r.get('method_code') == 'COD'
               and r.get('provider_code') in carriers]
    keys = _keys([oid, *(r.key for r in shipments), *(r.get('tracking_no') for r in shipments),
                  *(r.get('provider_txn_id') for r in payment), *(r.get('provider_order_ref') for r in payment),
                  *(r.get('channel_order_ref') for r in rows('sales_orders') if r.key == oid)])
    # Match the order to individual payout lines before examining a payout total.
    batches = defaultdict(list)
    for line in rows('settlement_lines'):
        sid = line.get('settlement_id')
        if (sid and line.get('provider_code') in carriers | {None}
                and keys & _keyed(line, 'provider_txn_id', 'channel_order_ref')):
            batches[sid].append(line.ref.short())
    headers = {r.key: r for r in rows('settlements') if r.get('provider_code') in carriers
               and (not r.get('settlement_date') or r.get('settlement_date') <= ctx.as_of_date)}
    dates = {r.get('remitted_at').date() for r in reported if r.get('remitted_at')
             and r.get('remitted_at').date() <= ctx.as_of_date}
    # Same carrier and reported date is a search hint only. Never select an
    # arbitrary subset of orders to make a bank credit add up.
    daily = defaultdict(list)
    for r in rows('cod_shipments'):
        if (r.get('carrier') in carriers and r.get('remitted_at') and r.get('remitted_at').date() in dates
                and r.get('carrier_fee_vnd') is not None and r.get('cod_amount_vnd') is not None):
            daily[r.get('carrier'), r.get('remitted_at').date()].append(
                r.get('cod_amount_vnd') - r.get('carrier_fee_vnd'))
    grouped = {sum(amt) for amt in daily.values() if len(amt) > 1}
    for sid, header in headers.items():
        if (header.get('settlement_date') in dates and header.get('net_vnd') in grouped | {net}
                or keys & _keyed(header, 'bank_reference')):
            batches.setdefault(sid, [])
    batch_keys = _keys([*batches, *(headers[sid].get('bank_reference') for sid in batches if sid in headers)])
    allocations = {a.source.key: a for a in release.allocations if a.source.collection == 'bank_statement'}
    candidates = []
    for bank in rows('bank_statement'):
        amount = bank.get('amount_vnd')
        day = bank.get('booking_date')
        if not amount or amount <= 0 or not day or day > ctx.as_of_date:
            continue
        refs = _keyed(bank, 'bank_ref', 'end_to_end_id')
        allocation = allocations.get(bank.key)
        if batch_keys & refs:
            reason = 'batch_reference'
        elif keys & refs:
            reason = 'order_reference'
        elif allocation is None or allocation.layer != 'bank->unapplied':
            continue
        elif day in dates and amount in grouped:
            reason = 'same_day_sum'
        elif day in dates and amount == net:
            reason = 'same_day_amount'
        elif (bank.get('counterparty') in carriers and (amount == net or day in dates and amount in {
                h.get('net_vnd') for h in headers.values() if h.key in batches})
              and any(r.get('delivered_at') and r.get('delivered_at').date() <= day for r in shipments)):
            reason = 'carrier_amount'
        else:
            continue
        candidates.append(dict(ref=bank.ref.short(), amount_vnd=amount, day=day.isoformat(), reason=reason,
                               missing_reference=not bool(_keys([bank.get('end_to_end_id')])),
                               assigned=bool(allocation and allocation.layer != 'bank->unapplied')))
    candidates.sort(key=lambda r: (not r['reason'].endswith('_reference'), r['day'], r['ref']))
    visible = candidates[:8]
    batch_rows = [dict(id=sid, line_refs=batches[sid][:6], member_line=bool(batches[sid]),
                       has_header=sid in headers,
                       missing_reference=sid not in headers or not headers[sid].get('bank_reference'),
                       total_vnd=headers[sid].get('net_vnd') if sid in headers else None)
                  for sid in sorted(batches, key=lambda s: (not batches[s], s))[:8]]
    missing = []
    if not batch_rows or not any(r['member_line'] for r in batch_rows):
        missing.append('Bảng kê gắn vận đơn với mã lô')
    if not batch_rows or any(r['missing_reference'] for r in batch_rows):
        missing.append('Mã chuyển tiền của hãng cho lô này')
    if not visible or any(r['missing_reference'] for r in visible):
        missing.append('Báo có ngân hàng kèm mã tham chiếu khớp lô')
    missing.append('Xác nhận phần tiền của đơn trong lô và đối chiếu lại số dư')
    refs = [*(r.ref.short() for r in reported or shipments),
            *(ref for b in batch_rows for ref in b['line_refs']),
            *(headers[b['id']].ref.short() for b in batch_rows if b['has_header']),
            *(r['ref'] for r in visible)]
    return dict(blocked=bool(reported or batches or candidates), reported=bool(reported), batches=batch_rows,
                credits=visible, credit_count=len(candidates), batch_count=len(batches), missing=missing,
                source_refs=list(dict.fromkeys(refs)))
