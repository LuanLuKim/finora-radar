"""The case file an investigator reads first: structured fields, source wording and links, with people as labels."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
import json
import re

from backend.agents.people import People, fold
from backend.common.canonical import to_plain
from backend.contracts.released_case import RECORD_FIELDS
from backend.data_integration.models import Record

# What somebody wrote in the source system. It is a statement by its author, never a verified fact.
WORDING = {
    'sales_orders': ('note',), 'payments': ('description', 'failure_reason'), 'refunds': ('reason_text',),
    'settlement_lines': ('description',), 'bank_statement': ('description',), 'ops_tickets': ('symptom', 'latest_note'),
}
PERSON = {'sales_orders': 'customer_name', 'payments': 'payer_name', 'bank_statement': 'counterparty'}
_COMPANY = re.compile(r'(?:cty|cong ty|ct tnhh|dntn|doanh nghiep|hop tac xa|htx|ho kinh doanh|hkd)\b')
TICKET_FIELDS = 'status opened_at updated_at'
TEXT_FIELD = 'source_text'
MAX_RECORDS, MAX_BYTES, MAX_TEXT = 32, 14_000, 300
# Search range around a pending transfer. These are leads to read, not a matching rule.
LEAD_DAYS_BEFORE, LEAD_DAYS_AFTER, MAX_CREDITS, MAX_RIVALS = 1, 10, 10, 10
PAYOUT_DAYS_AFTER, MAX_TAKEN_OFF = 45, 6   # carriers and platforms pay out in batches, later than a customer


def related_records(scope, index, records: Mapping[str, Record], snapshot, merchant_id: str) -> dict[str, Record]:
    """Unallocated credits and open payments around this case, the orders behind those payments, and their tickets."""
    from backend.financial_intelligence.matching import open_transfers, transfer_credits
    leads: dict[str, Record] = {}
    matched = set(index.bank_payment.values())
    mine = [p for p in open_transfers(index) if p.ref.short() in records and p.key not in matched]
    free = [b for b in transfer_credits(index) if b.key not in index.bank_payment]
    for payment in mine:
        start = payment.get('initiated_at').date()
        low, high = start - timedelta(days=LEAD_DAYS_BEFORE), start + timedelta(days=LEAD_DAYS_AFTER)
        near = sorted((b for b in free if low <= b.get('booking_date') <= high),
                      key=lambda b: (abs((b.get('booking_date') - start).days), b.key))
        rivals = sorted((q for q in open_transfers(index) if q.key not in matched
                         and abs((q.get('initiated_at').date() - start).days) <= LEAD_DAYS_AFTER),
                        key=lambda q: (abs((q.get('initiated_at').date() - start).days), q.key))
        for row in (*near[:MAX_CREDITS], *rivals[:MAX_RIVALS]):
            leads[row.ref.short()] = row
    leads.update(_payout_leads(scope, index, records, snapshot, free))
    orders = {row.get('order_id') for row in (*records.values(), *leads.values())} | {
        row.key for row in records.values() if row.collection == 'sales_orders'}
    for row in snapshot.records('sales_orders'):
        if row.merchant_id == merchant_id and row.key in orders:
            leads[row.ref.short()] = row
    # A ticket on a competing order is evidence too, and its absence is a difference the investigator may use.
    for row in snapshot.records('ops_tickets'):
        if row.merchant_id == merchant_id and row.get('order_id') in orders:
            leads[row.ref.short()] = row
    return leads


def _payout_leads(scope, index, records: Mapping[str, Record], snapshot, free: list[Record]) -> dict[str, Record]:
    """For a sale a carrier or platform still has to pay out: its credits, other sales it owes, and what it takes off."""
    leads: dict[str, Record] = {}
    owed = [p for p in index.payments.values() if scope.partner_of(p) and scope.part(p)]
    for payment in (p for p in owed if p.ref.short() in records):
        partner, start = scope.partner_of(payment), payment.get('initiated_at').date()

        def near(row: Record) -> tuple:
            return abs((row.get('initiated_at').date() - start).days), row.key

        credits = sorted((b for b in free if scope.partner_of(b) == partner
                          and start <= b.get('booking_date') <= start + timedelta(days=PAYOUT_DAYS_AFTER)),
                         key=lambda b: (b.get('booking_date'), b.key))
        rivals = sorted((q for q in owed if scope.partner_of(q) == partner and near(q)[0] <= LEAD_DAYS_AFTER), key=near)
        taken = [row for name in ('refunds', 'cod_shipments') for row in snapshot.records(name)
                 if row.merchant_id == payment.merchant_id and scope.partner_of(row) == partner and scope.part(row)]
        taken = sorted((row for row in taken if row.get('order_id') in index.orders and abs(
            (index.orders[row.get('order_id')].get('order_time').date() - start).days) <= PAYOUT_DAYS_AFTER), key=lambda row: row.key)
        leads.update((row.ref.short(), row) for row in (*credits[:MAX_CREDITS], *rivals[:MAX_RIVALS], *taken[:MAX_TAKEN_OFF]))
    sales = {row.get('order_id') for row in leads.values() if row.collection == 'payments'}
    leads.update((row.ref.short(), row) for row in snapshot.records('cod_shipments')
                 if row.get('order_id') in sales and leads and row.merchant_id == next(iter(leads.values())).merchant_id)
    return leads


def people_of(scope) -> People:
    """The buyer of the case order gets the first label."""
    people = People(wording=[str(value) for row in scope.records.values() for name in WORDING.get(row.collection, ())
                             if (value := row.fields.get(name))])
    own = {order.order_id for order in scope.orders}
    rows = sorted(scope.records.values(), key=lambda row: (
        row.collection != 'sales_orders' or row.key not in own, row.collection != 'sales_orders', row.ref.short()))
    for row in rows:
        name = _person(row, scope)
        if name:
            people.know(name)
            people.label(name)
    return people


def _person(row: Record, scope) -> str | None:
    field = PERSON.get(row.collection)
    if field is None or row.collection == 'bank_statement' and (
            not scope.is_customer_credit(row.key) or scope.partner_of(row)):
        return None
    name = row.get(field)
    return None if name and _COMPANY.match(fold(name)) else name


def case_file(scope, people: People) -> dict[str, dict]:
    """One row per record. Values come from the source; a label replaces every person."""
    own = {order.order_id for order in scope.orders}

    def rank(row: Record) -> tuple:
        order = row.key if row.collection == 'sales_orders' else row.get('order_id')
        return (order not in own, row.collection in ('gl_journal', 'ar_subledger'), row.ref.short())

    result: dict[str, dict] = {}
    size = 0
    for row in sorted(scope.records.values(), key=rank):
        names = RECORD_FIELDS.get(row.collection, TICKET_FIELDS).split()
        entry = {name: value for name in names if (value := to_plain(row.fields.get(name))) is not None}
        if row.collection == 'sales_orders':
            entry['order_ref'] = row.get('channel_order_ref')
            entry['items'] = scope.items_of(row.key)
            entry['city'] = row.get('ship_city')
        elif row.get('order_id'):
            entry['order'] = f"sales_orders:{row.get('order_id')}"
        if scope.partner_of(row) and row.collection != 'bank_statement' and (part := scope.part(row)):
            # What the partner still has to pay for this sale, or takes off its next payout.
            entry['due_vnd' if part > 0 else 'taken_off_vnd'] = abs(part)
        name = _person(row, scope)
        if name:
            entry['person'] = people.label(name)
        elif row.collection == 'bank_statement' and row.get('counterparty'):
            entry['partner'] = row.get('counterparty')
        parts = dict.fromkeys(filter(None, (people.text(row.get(field)) for field in WORDING.get(row.collection, ()))))
        if parts:
            entry[TEXT_FIELD] = ' | '.join(parts)[:MAX_TEXT]
        entry = {key: value for key, value in entry.items() if value not in (None, '', [])}
        size += len(json.dumps(entry, ensure_ascii=False).encode())
        if len(result) >= MAX_RECORDS or size > MAX_BYTES:
            break
        result[row.ref.short()] = entry
    return result


def legend(scope, people: People) -> list[dict]:
    """Which documents carry each label. A person allowed to open them can see who it is; no name is stored here."""
    rows: dict[str, list[str]] = {}
    for ref, row in sorted(scope.records.items()):
        name = _person(row, scope)
        if name:
            rows.setdefault(people.label(name), []).append(ref)
    return [dict(label=label, refs=refs[:6]) for label, refs in sorted(rows.items())]
