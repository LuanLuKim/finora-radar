"""Order-level evidence for the merchant's receipt list, lookup and accountant workspace."""
from collections import defaultdict

from backend.financial_intelligence.matching import CAPTURE_OK
from backend.governance.refund import refundable_transactions

from .journey import OrderBook, _iso, _day
from .plain import partner_name


def _fields(record, names):
    return {name: record.get(name) for name in names.split()}


def _allocations(book):
    entries = defaultdict(list)
    for item in book.release.allocations:
        if not item.target or item.layer not in ('bank->settlement', 'bank->order'):
            continue
        bank = book.records.get(f'bank_statement:{item.source.key}')
        if bank:
            entries[item.target.key].append(dict(
                id=bank.key, ref=bank.get('bank_ref'), amount_vnd=item.amount_vnd,
                date=_day(bank.get('booking_date')), value_date=_day(bank.get('value_date'))))
    return entries


def _batches(book, oid, entries):
    grouped = defaultdict(list)
    for line in book._linked(oid, 'settlement_lines'):
        grouped[line.get('settlement_id')].append(dict(
            id=line.key, type=line.get('line_type'), amount_vnd=line.get('amount_vnd'),
            txn_ref=line.get('provider_txn_id')))
    for sid, lines in grouped.items():
        batch = book.settlements.get(sid)
        bank = entries.get(sid, [])
        yield dict(id=sid, provider=partner_name(batch.get('provider_code')) if batch else None,
                   net_vnd=batch.get('net_vnd') if batch else None,
                   bank_ref=batch.get('bank_reference') if batch else None,
                   date=_day(batch.get('settlement_date')) if batch else None,
                   bank_id=bank[0]['id'] if len(bank) == 1 else None,
                   bank_date=max((b['date'] for b in bank if b['date']), default=None),
                   bank_amount_vnd=sum(b['amount_vnd'] for b in bank) if bank else None,
                   bank=bank, lines=lines)


def order_facts(ctx, release, cases):
    """All monetary amounts come from the same release. Never serialize raw customer or bank records."""
    book = OrderBook(ctx, release)
    entries = _allocations(book)
    contracts = {c.contract_id: c for c in ctx.policy.contracts if c.merchant_id == release.merchant_id}
    ledgers = {r.get('order_id'): r for r in ctx.snapshot.records('ar_subledger')
               if r.merchant_id == release.merchant_id}
    related = defaultdict(list)
    for key, case in cases.items():
        if case['type'] == 'books':
            for oid, _, _, gap in case['orders']:
                related[oid].append(dict(key=key, title=case['title'], gap_vnd=gap))
    result = {}
    for oid, order in book.orders.items():
        state = book.states.get(oid)
        if not state:
            continue
        info = book.info(oid)
        for refund in info['refunds']:
            raw = book.records['refunds:' + refund['id']]
            refund.update(payment_id=raw.get('payment_id'), provider_refund_id=raw.get('provider_refund_id'))
        payments = [p['amount_vnd'] for p in info['payments'] if p['status'] in CAPTURE_OK or p['status'] == 'partial']
        term = contracts.get(state.expected.contract_id)
        provider = book.payment_provider(oid)
        case = cases.get(oid, {})
        keys = ([oid] if case else []) + [item['key'] for item in related[oid]]
        ledger = ledgers.get(oid)
        journal = None
        if ledger:
            journal = dict(id=ledger.key, updated_at=_iso(ledger.get('updated_at')), **_fields(
                ledger, 'invoice_ar_vnd fee_booked_vnd commission_booked_vnd withholding_booked_vnd '
                        'shipping_expense_booked_vnd bank_booked_vnd cash_booked_vnd open_ar_vnd liability_3387_vnd'))
        result[oid] = dict(
            info, id=oid, payable=info['payable_vnd'], primary_code=state.primary_code,
            case_keys=keys, case_key=keys[0] if keys else None, case_title=case.get('title'),
            book_issues=related[oid], books_gap_vnd=sum(i['gap_vnd'] for i in related[oid]) if related[oid] else None,
            amount_at_stake_vnd=case.get('amount'), refund_due_vnd=state.customer_refund_gross_vnd,
            refund_balance=({**{k: state.refund_balance[k] for k in ('status', 'settled_vnd', 'pending_vnd',
                             'remaining_vnd', 'max_new_request_vnd')}, 'release_id': release.release_id,
                             'transactions': refundable_transactions(state.refund_balance)}
                            if state.refund_balance else None),
            transit_vnd=state.transit_vnd, verification=state.verification, ledger=journal,
            collected_vnd=sum(payments) if payments and None not in payments else None,
            partner_name=partner_name(provider) if provider else case.get('party'),
            contract_id=state.expected.contract_id, fixed_fee_vnd=term.fixed_fee_vnd if term else None,
            components=state.expected.components, journey=book.journey(oid), bank=entries.get(oid, []),
            settlements=list(_batches(book, oid, entries)),
            **_fields(order, 'gmv_vnd discount_merchant_vnd discount_platform_vnd shipping_customer_vnd'))
    return result


def search_terms(fact):
    yield from (fact.get(k) for k in ('channel_ref', 'partner_ref', 'tracking_no', 'partner_name', 'channel'))
    yield from fact.get('case_keys', ())
    for item in fact.get('payments', ()):
        yield from (item['id'], item['txn_ref'])
    for item in fact.get('refunds', ()):
        yield from (item['id'], item['provider_refund_id'])
    for batch in fact.get('settlements', ()):
        yield from (batch['id'], batch['bank_ref'])
        yield from (line['id'] for line in batch['lines'])
    for source in [fact, *fact.get('settlements', ())]:
        for bank in source.get('bank', ()):
            yield from (bank['id'], bank['ref'])
