"""One complaint, two debit notices for the same amount three seconds apart. Only the records behind them differ."""
from backend.investigation.evidence_graph import Row, build
from backend.investigation.mei import Complaint

T1, T2 = '2026-11-18T10:00:00+07:00', '2026-11-18T10:00:03+07:00'
OPENED, NOW = '2026-11-19T09:00:00+07:00', '2026-11-20T09:00:00+07:00'
CASE = Complaint('CASE-1', 'M1', 'ACC-1', 500_000, 'P01', (('N1', T1, None), ('N2', T2, None)), OPENED)


def row(kind, key, known=T2, mid='M1', **fields):
    keep = {name: fields.pop(name) for name in ('permitted', 'replaced_by') if name in fields}
    return Row(mid, kind, key, fields, f'{kind}:{key}', known, **keep)


def state(source, synced=NOW, period='2026-11', at=T2, **extra):
    return row('mei_state', f'{source}-{period}', at, source=f'{source}:P01', synced_to=synced, period=period, **extra)


def entry(txn, at, status='completed', **extra):
    return row('mei_ledger', txn, at, account='ACC-1', txn_id=txn, amount_vnd=500_000, at=at, status=status, **extra)


def allocation(txn, invoice, **extra):
    return row('mei_allocation', f'AL-{txn}', txn_id=txn, invoice_id=invoice, period='2026-11', **extra)


def invoice(txn, number, duty=None, **extra):
    return row('mei_invoices', f'{number}-{txn}', txn_id=txn, invoice_id=number, obligation_id=duty or f'DUTY-{number}', **extra)


STATES = [state(s) for s in ('LEDGER', 'REVERSALS', 'ALLOCATION', 'INVOICES', 'BANK')]
TWO = [entry('T1', T1), entry('T2', T2)]


def world(*rows, states=None):
    return build([*(STATES if states is None else states), *rows], NOW)
