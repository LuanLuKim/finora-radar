"""One card order, its batch and its bank credit, written by hand so every expected status can be read off."""
from backend.investigation.evidence_graph import Row, build

DAY = '2026-11-04T16:30:00+07:00'
AS_OF = '2026-12-02T23:59:59+07:00'


def row(kind, key, at=DAY, mid='M1', copy_of=None, **fields):
    keep = {name: fields.pop(name) for name in ('permitted', 'replaced_by') if name in fields}
    return Row(mid, kind, key, fields, copy_of or f'{kind}:{key}', at, **keep)


def order(mid='M1', oid='O1', txn='T1', batch='B1', line='L1', amount=1_000_000, fee=22_000, at=DAY):
    return [
        row('sales_orders', oid, at, mid, order_id=oid, customer_payable_vnd=amount),
        row('payments', f'P-{oid}', at, mid, order_id=oid, provider_txn_id=txn, status='success', amount_vnd=amount,
            method_code='CARD', completed_at='2026-11-03T10:00:00+07:00'),
        row('settlement_lines', f'{line}-1', at, mid, settlement_id=batch, provider_txn_id=txn, line_type='sale', amount_vnd=amount),
        row('settlement_lines', f'{line}-2', at, mid, settlement_id=batch, provider_txn_id=txn, line_type='payment_fee', amount_vnd=-fee)]


def batch(mid='M1', key='B1', net=978_000):
    return row('settlements', key, mid=mid, settlement_id=key, status='paid', net_vnd=net, bank_reference=f'REF-{key}',
               bank_account_no='ACC', settlement_date='2026-11-04')


def credit(mid='M1', key='C1', ref='REF-B1', amount=978_000, **extra):
    return row('bank_statement', key, mid=mid, end_to_end_id=ref, account_no='ACC', amount_vnd=amount, **extra)


def contract(key='K1', bps=220, **extra):
    return row('contracts', key, '2026-11-01T00:00:00+07:00', method_code='CARD', percent_bps=bps, fixed_fee_vnd=0,
               effective_from='2026-11-01', effective_to=None, **extra)


def world():
    return [*order(), batch(), credit(), contract()]


def index(rows=None, as_of=AS_OF):
    return build(world() if rows is None else rows, as_of)
