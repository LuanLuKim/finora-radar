"""Check allocations an investigator proposes from wording. A proposal changes no balance: the accountant decides."""
from __future__ import annotations

from collections import defaultdict
import re

from backend.agents.people import LABEL, fold
from backend.financial_intelligence.matching import norm_name

from .case_file import TEXT_FIELD
from .near_codes import nearly_named
from .recheck import reconcile_all
from .timing import before_bill, timing
from .ways import with_rest

MAX_LINKS = 8
REFUTED = {
    'link_outside_case': 'one of these records is not part of this case',
    'credit_not_free': 'this money is already allocated to another order',
    'payment_not_open': 'this payment is not waiting for money',
    'paid_before_order': 'the money arrived before this bill existed',
    'payer_does_not_fit': 'this sender cannot pay this order: only the partner that collected a sale pays it out',
    'amounts_differ': 'the sums of the group are not equal',
    'no_quoted_source': 'no quoted wording and no bill time singles this order out; a match needs a `mentions` claim that quotes the '
                        'source_text of the credit, the order or its ticket',
    # An allocation has to say which money paid which order, whatever the wording is.
    'mixed_group': 'several credits are tied to several orders at once, so nothing says which money pays which order; link each credit '
                   'only to the orders it pays',
    'case_not_covered': 'the match does not pay an order of this case',
    'does_not_reconcile': 'reconciling the shop again with this match leaves an order open or another one worse',
}
# Words too common in memos and product names to tell one order from another.
_COMMON = frozenset("don hang tien cho cua mua ban tra bo cai chiec doi size mau va voi".split())


def _component(pairs: list[tuple[str, str]]) -> list[list[tuple[str, str]]]:
    groups: list[tuple[set, list]] = []
    for pair in pairs:
        joined = [group for group in groups if group[0] & set(pair)]
        nodes, rows = set(pair), [pair]
        for group in joined:
            nodes |= group[0]
            rows = group[1] + rows
            groups.remove(group)
        groups.append((nodes, rows))
    return [rows for _, rows in groups]


def _payment_of(scope, target: str) -> str | None:
    """An order stands for its only open payment. A refund or a returned parcel stands for what a partner took off."""
    if target.startswith(('payments:', 'refunds:', 'cod_shipments:')):
        return target if target in scope.records else None
    order = target.split(':', 1)[1]
    rows = [ref for ref, row in scope.records.items() if row.collection == 'payments'
            and row.get('order_id') == order and scope.part(row)]
    return rows[0] if len(rows) == 1 else None


def _sender_bought_all(credits, sales) -> bool:
    """One named person sent every credit and is the buyer of every order."""
    names = {norm_name(row.get('counterparty')) for row in credits}
    return len(names) == 1 and names != {''} and names == {norm_name(row.get('payer_name')) for row in sales}


def _checks(scope, sources: list[str], payments: list[str]) -> dict:
    """What code compared besides the wording, so an accountant sees more than a quote. Facts only, no verdict."""
    # A key called "payer" would hold a person and be redacted on the way out.
    credits = [scope.records[ref] for ref in sources]
    sales = [scope.records[ref] for ref in payments if scope.part(scope.records[ref]) > 0]
    placed = sorted(row.get('initiated_at') for row in sales if row.get('initiated_at'))
    booked = sorted(row.get('booking_date') for row in credits)
    if any(scope.partner_of(row) for row in sales):
        name_check = 'partner'
    else:
        names = [norm_name(row.get('counterparty')) for row in credits]
        buyers = {norm_name(row.get('payer_name')) for row in sales} - {''}
        name_check = 'unnamed' if not all(names) or not buyers else 'same' if set(names) <= buyers else 'other'
    amounts = {scope.part(row) for row in sales}
    rivals = sorted({f"sales_orders:{row.get('order_id')}" for ref, row in scope.records.items()
                     if row.collection == 'payments' and ref not in payments and scope.part(row) in amounts
                     and any(scope.can_pay(credit, row) for credit in credits)})
    return dict(placed=[at.isoformat() for at in placed], booked=[day.isoformat() for day in booked],
                days=(booked[-1] - placed[0].date()).days if placed else None, name_check=name_check,
                rivals=rivals, sender_bought_all=_sender_bought_all(credits, sales))


def _clues(scope, orders: set[str], support: list[dict]) -> list[str]:
    """Which kind of sign tied the money to the order. Kinds only: no code, name or wording is kept."""
    rows = [scope.records[ref] for ref in sorted(orders) if ref in scope.records]
    codes = [re.sub(r'\D', '', row.get('channel_order_ref') or '') for row in rows]
    goods = {word for row in rows for item in scope.items_of(row.key) or () for word in re.findall(r'[a-z]{3,}', fold(str(item)))}
    buyers = {scope.people.label(name) for row in rows if (name := row.get('customer_name'))}
    found = set()
    for item in support:
        kind, quote = item['ref'].split(':', 1)[0], item['quote']
        if kind in ('sales_orders', 'ops_tickets'):
            found.add('order_note' if kind == 'sales_orders' else 'ticket')
            continue
        if any(code.endswith(number) or code.startswith(number) for number in re.findall(r'\d{2,}', quote) for code in codes if code):
            found.add('order_code')
        if (set(re.findall(r'[a-z]{3,}', fold(quote))) - _COMMON) & goods:
            found.add('goods')
        if any(re.search(rf'\b{re.escape(label)}\b', quote) for label in buyers if label.startswith(LABEL)):
            found.add('buyer_name')
    return sorted(found)


def checked_links(proposed: list[dict], scope, quotes: dict[str, list[str]]) -> tuple[list[dict], list[dict]]:
    """Accept a group only if the money is free, sums agree to the dong, a quoted source or the clock singles it out,
    and the shop still reconciles with this match in place.

    ``quotes`` maps a record to the fragments of its wording that the investigator cited and code verified.
    """
    accepted, rejected, pairs = [], [], []
    for item in proposed[:MAX_LINKS]:
        source, target = item['source'], item['target']
        payment = _payment_of(scope, target)
        reason = None
        if source not in scope.records or not source.startswith('bank_statement:') or payment is None:
            reason = 'link_outside_case'
        elif not scope.is_free_credit(source.split(':', 1)[1]):
            reason = 'credit_not_free'
        elif not scope.part(scope.records[payment]):
            reason = 'payment_not_open'
        elif payment.startswith('payments:') and before_bill(scope.records[source], scope.records[payment]):
            reason = 'paid_before_order'
        elif not scope.can_pay(scope.records[source], scope.records[payment]):
            reason = 'payer_does_not_fit'
        if reason:
            rejected.append(dict(source=source, target=target, reason=reason))
        elif (source, payment) not in pairs:
            pairs.append((source, payment))
    own = {order.order_id for order in scope.orders}
    clock = timing(scope)
    for group in _component(pairs):
        sources = sorted({source for source, _ in group})
        payments = sorted({payment for _, payment in group})
        orders = {f"sales_orders:{scope.records[ref].get('order_id')}" for ref in payments}
        paid = sum(scope.records[ref].get('amount_vnd') for ref in sources)
        due = sum(scope.part(scope.records[ref]) for ref in payments)
        # More than the order costs: allowed for one transfer and one order, when no other set of orders takes the whole amount.
        left = paid - due if len(group) == 1 and paid > due and frozenset(group) in with_rest(scope) else 0
        support = [dict(ref=ref, quote=quote) for ref in sorted({*sources, *payments, *orders, *(
            ref for ref, row in scope.records.items() if row.collection == 'ops_tickets'
            and f"sales_orders:{row.get('order_id')}" in orders)}) for quote in quotes.get(ref, ())]
        timed = len(group) == 1 and (clock.get(group[0][0]) or {}).get('settled') == group[0][1]
        reason = ('mixed_group' if min(len(sources), len(payments)) > 1 else 'amounts_differ' if paid - left != due else 'no_quoted_source' if not support and not timed else
                  'case_not_covered' if not own & {ref.split(':', 1)[1] for ref in orders} else None)
        trial = None if reason else reconcile_all(scope, group, left)
        if trial and trial['status'] == 'fails':
            reason = 'does_not_reconcile'
        if reason:
            rejected.extend(dict(source=source, target=target, reason=reason) for source, target in group)
            continue
        accepted.append(dict(
            links=[dict(source=source, target=target, order=f"sales_orders:{scope.records[target].get('order_id')}")
                   for source, target in group],
            total_vnd=paid, support=support, clues=sorted({*_clues(scope, orders, support), *(('clock',) if timed else ()), *(('near_code',) if nearly_named(scope, frozenset(group)) else ())}), status='needs_accountant',
            checks=dict(_checks(scope, sources, payments), clock=clock.get(group[0][0]) if len(group) == 1 else None, recheck=trial),
            **(dict(left_vnd=left) if left else {}),
            after_fee=any(scope.partner_of(scope.records[ref]) for ref in payments),
            taken_off_vnd=-sum(min(scope.part(scope.records[ref]), 0) for ref in payments)))
    return accepted, rejected


def quoted(claims) -> dict[str, list[str]]:
    result: dict[str, list[str]] = defaultdict(list)
    for claim in claims:
        if claim.field == TEXT_FIELD and claim.relation == 'mentions':
            result[claim.ref].append(claim.value)
    return result
