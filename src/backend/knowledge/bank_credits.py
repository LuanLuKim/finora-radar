"""Owner labels for unmatched statement credits. Never alter the financial release or ledger."""
import re
from collections import Counter, defaultdict

from backend.common.canonical import digest
from backend.governance.audit import record_audit
from backend.governance.authz import require
from backend.shared_state.errors import VersionConflict


KIND = 'bank_credit_source'
UNKNOWN = 'unidentified_credit'
FUNDING = 'owner_funding'


def _public_ref(mid, key):
    return key if re.fullmatch(r'[a-zA-Z]{1,10}-\d{1,8}', key) else 'ref-' + digest([mid, key])[:16]


def _payouts(ctx, release):
    """Expose order subtotals only when one booked credit covers the complete, balanced batch."""
    mid = release.merchant_id
    headers = {h.key: h.get('net_vnd') for h in ctx.snapshot.records('settlements') if h.merchant_id == mid}
    orders = {o.order_id for o in release.orders if o.merchant_id == mid}
    details = defaultdict(dict)
    for line in ctx.snapshot.records('settlement_lines'):
        if line.merchant_id == mid:
            details[line.get('settlement_id')][line.key] = line.get('amount_vnd')
    counts = Counter(a.source for a in release.allocations)
    credits = defaultdict(list)
    lines = {}
    for a in release.allocations:
        if a.layer == 'bank->settlement' and a.target:
            credits[a.target.key].append(a)
        if a.layer in ('settlement->order', 'settlement->period') and counts[a.source] == 1:
            lines[a.source.key] = a
    linked = {}
    for sid, banks in credits.items():
        if len(banks) != 1 or counts[banks[0].source] != 1:
            continue
        bank, rows = banks[0], details[sid]
        if (not rows or any(type(v) is not int for v in rows.values())
                or not sum(rows.values()) == headers.get(sid) == bank.amount_vnd):
            continue
        parts = defaultdict(int)
        for key, amount in rows.items():
            a = lines.get(key)
            if not a or a.amount_vnd != amount:
                break
            if a.layer == 'settlement->order':
                if not a.target or a.target.key not in orders:
                    break
                parts[a.target.key] += amount
        else:
            if parts:
                linked[bank.source.key] = dict(
                    batch_id=_public_ref(mid, sid), net_vnd=bank.amount_vnd,
                    orders=[dict(order_id=_public_ref(mid, oid), amount_vnd=amount)
                            for oid, amount in sorted(parts.items())],
                    period_vnd=bank.amount_vnd - sum(parts.values()))
    return linked


def _credits(ctx, release):
    mid = ctx.merchant_id
    if mid != release.merchant_id or ctx.snapshot.snapshot_digest != release.input_versions['snapshot_digest']:
        raise PermissionError('statement outside release scope')
    labels = {item.statement_line.key: item.label for item in release.bank_lines}
    batches = _payouts(ctx, release)
    allocations = {a.source.key: a.layer for a in release.allocations if a.source.collection == 'bank_statement'}
    for record in ctx.snapshot.records('bank_statement'):
        amount, day = record.get('amount_vnd'), record.get('booking_date')
        if record.merchant_id != mid or not amount or amount <= 0 or day is None or day > ctx.as_of_date:
            continue
        key = record.key
        source = labels.get(key, UNKNOWN)
        if source == 'customer_transfer' and allocations.get(key) != 'bank->order':
            source = UNKNOWN
        # Avoid exposing free text, account-like values or arbitrary path components from imported IDs.
        public = _public_ref(mid, key)
        identity = digest([mid, record.payload_digest_input()])
        batch = batches.get(key)
        yield identity, dict(merchant_id=mid, release_id=release.release_id, statement_id=public,
                             day=day.isoformat(), amount_vnd=amount, source=source, editable=source == UNKNOWN,
                             batch=batch if source == 'payout' and batch and batch['net_vnd'] == amount else None)


def _sales_debits(ctx, release, start, cut):
    """Debits tied to an order or a payout batch; account fees are not sales money."""
    tied = {a.source.key for a in release.allocations
            if a.source.collection == 'bank_statement' and a.layer in ('bank->order', 'bank->settlement')}
    return -sum(r.get('amount_vnd') for r in ctx.snapshot.records('bank_statement')
                if r.merchant_id == release.merchant_id and r.key in tied
                and (r.get('amount_vnd') or 0) < 0 and r.get('booking_date') is not None
                and start <= r.get('booking_date') <= min(cut, ctx.as_of_date))


def credit_report(store, bindings, start, cut):
    """Sum each booked credit once, independent of allocations to orders or periods."""
    rows = []
    incomplete = []
    debits = 0
    for shop, ctx, release in bindings:
        if shop['id'] != ctx.merchant_id:
            raise PermissionError('statement outside merchant scope')
        coverage = ctx.snapshot.coverage.get('bank_statement')
        if (not coverage or coverage.status != 'complete' or not coverage.usable_window
                or not coverage.usable_window.covers(start, cut)):
            incomplete.append(shop['id'])
        debits += _sales_debits(ctx, release, start, cut)
        notes = {entry['key']: entry for entry in store.list('Z11', KIND, shop['id'])}
        for identity, row in _credits(ctx, release):
            if not start.isoformat() <= row['day'] <= cut.isoformat():
                continue
            note = notes.get(identity) if row['editable'] else None
            row['version'] = note['version'] if note else 0
            if note:
                row['source'] = note['payload']['source']
                row['confirmed_by'] = note['payload']['confirmed_by']
                row['confirmed_at'] = note['created_at']
            rows.append(row)
    rows.sort(key=lambda row: (row['day'], row['merchant_id'], row['statement_id']), reverse=True)
    total = sum(row['amount_vnd'] for row in rows)
    unknown = sum(row['amount_vnd'] for row in rows if row['source'] == UNKNOWN)
    outside = sum(row['amount_vnd'] for row in rows if row['source'] in (FUNDING, 'bank_interest'))
    # Netted by the partner before payout, so sales received it but the statement never did.
    offset = -sum(row['batch']['period_vnd'] for row in rows if row['batch'])
    return dict(batch_offset_vnd=offset, sales_debits_vnd=debits, total_vnd=total, sales_credits_vnd=total - unknown - outside,
                unidentified_vnd=unknown, non_sales_vnd=outside, incomplete_stores=incomplete, items=rows)


def classify_credit(store, ctx, release, principal, statement_id, body):
    mid = ctx.merchant_id
    if require(principal, mid, 'investigate') != 'owner' or not principal.explicit:
        raise PermissionError('explicit owner required')
    version = body.get('expected_version')
    if (set(body) != {'expected_version', 'release_id', 'source'} or type(version) is not int or version < 0
            or body.get('source') not in (UNKNOWN, FUNDING) or not isinstance(body.get('release_id'), str)
            or not body['release_id']):
        raise ValueError('invalid credit source')
    if body['release_id'] != release.release_id:
        raise VersionConflict('statement changed')
    for identity, row in _credits(ctx, release):
        if row['statement_id'] != statement_id or not row['editable']:
            continue
        payload = dict(merchant_id=mid, statement_id=statement_id, source=body['source'],
                       confirmed_by=principal.name, actor=principal.account_id, release_id=release.release_id)
        with store.transaction(mid):
            receipt = store.put('Z11', KIND, mid, identity, payload, 'knowledge', expected_version=version,
                                expected_release_id=release.release_id)
            record_audit(store, mid, principal, 'bank_credit_classified', statement_id,
                         dict(source=body['source'], version=receipt['version'], release_id=release.release_id))
        return dict(merchant_id=mid, statement_id=statement_id, release_id=release.release_id,
                    version=receipt['version'], source=body['source'])
    raise KeyError('no editable credit')
