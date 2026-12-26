"""Reconcile the shop again as if a proposed match were true, and see whether the books close.

A match is a hypothesis. Code rebuilds the shop's records in memory with that match in place, runs the whole
reconciliation once more and compares it with the released one. It must close the order it claims to pay, keep every
bank line accounted for and leave no other order worse off. The run is a trial: it is never released, stored or booked.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import re

from backend.data_integration.models import Record
from backend.financial_intelligence.context import assess_capabilities
from backend.financial_intelligence.diagnosis import diagnose
from backend.financial_intelligence.integrity import check_integrity
from backend.financial_intelligence.matching import build_index

from .near_codes import nearly_named
from .ways import plans_for_case, with_rest

RECHECK_VERSION = 'recheck-v6'
MAX_TRIED = 300   # about a millisecond each, so every way of an ordinary case is tried
MAX_LISTED = 12
HOW_TO_READ = (
    'Code listed the ways free money can pay these orders in full, up to three orders or three credits each, and reconciled the '
    'shop again with every one. `closes` means the way is possible, not that it is true. Weigh each way against the wording, '
    'the people, the times and the tickets. `named` lists the orders of that way whose code the credit itself writes out, '
    '`named_elsewhere` the orders it writes out that this way does not pay, `nearly_named` is true when the credit writes codes one slip or a bank cut away from exactly these orders, and `tickets` the tickets on its orders. Read '
    'the text to see whether it pays, refuses or corrects a named order. Propose the way those signs support when no other way fits them as well. The '
    'accountant confirms it, so a missing order code alone is no reason to hold back. Leave the money open when two ways '
    'fit the signs equally, or when the wording says the money is for something else.')
MAX_WITH_REST = 8
REST_HOW_TO_READ = (
    'No set of open orders takes the whole of these credits. This is the one exception to equal sums: a credit may pay one order in full and '
    'bring more. The amount is no sign here. Propose a pair only when the wording of the credit points to that order, by its code (also '
    'misspelled) or by a sign the shop has explained in its lessons, and cite those words. Otherwise leave the money open. The rest stays '
    'apart for the accountant: do not say it is a tip, a debt or income.')
_LINE = {'refunds': 'refund', 'cod_shipments': 'shipping_fee'}


def _row(collection: str, key: str, like: Record, **fields) -> Record:
    return replace(like, collection=collection, key=key, fields=fields, tokens=(), ref=replace(like.ref, collection=collection, key=key))


def _shares(scope, plan) -> list[tuple[str, str, int]]:
    """Split the links into (credit, payment, amount) so that each bank line keeps its total."""
    left = {source: scope.records[source].get('amount_vnd') for source, _ in plan}
    due = {target: scope.part(scope.records[target]) for _, target in plan}
    shares = []
    for source, target in sorted(plan):
        amount = min(left[source], due[target])
        if amount > 0:
            shares.append((source, target, amount))
            left[source] -= amount
            due[target] -= amount
    return shares


def _what_if(scope, plan):
    """The shop's records with this match in place, and the transfers it assumes. None when the terms are unknown."""
    snapshot, expected = scope._ctx.snapshot, {order.order_id: order.expected for order in scope._release.orders}
    bank, assumed = {row.key: [row] for row in snapshot.records('bank_statement')}, {}
    settlements, lines = [], []
    by_partner = {source for source, target in plan if scope.partner_of(scope.records[target])}
    direct = [link for link in plan if link[0] not in by_partner]
    pieces = defaultdict(list)
    for source, target, amount in _shares(scope, direct):
        pieces[source].append((target, amount))
    for source, parts in pieces.items():
        credit = scope.records[source]
        if spare := credit.get('amount_vnd') - sum(amount for _, amount in parts):
            parts = [*parts, (None, spare)]
        rows = [credit] if len(parts) == 1 else [
            _row('bank_statement', f'{credit.key}/{n}', credit, **{**credit.fields, 'statement_line_id': f'{credit.key}/{n}', 'amount_vnd': amount})
            for n, (_, amount) in enumerate(parts, 1)]
        bank[credit.key] = rows
        assumed.update((row.key, target.split(':', 1)[1]) for row, (target, _) in zip(rows, parts) if target)
    for source in sorted(by_partner):
        # The statement this partner would have to send: contract terms for each sale, less what it may take off.
        credit, batch = scope.records[source], f'WHATIF-{source}'
        partner = scope.partner_of(credit)
        bank[credit.key] = [replace(credit, fields={**credit.fields, 'end_to_end_id': batch})]
        settlements.append(_row('settlements', batch, credit, settlement_id=batch, merchant_id=credit.merchant_id, provider_code=partner,
                                settlement_date=credit.get('booking_date'), status='paid', net_vnd=credit.get('amount_vnd'), bank_reference=batch))
        for target in sorted(target for used, target in plan if used == source):
            row = scope.records[target]
            sale = scope._index.orders.get(row.get('order_id'))
            terms = expected.get(row.get('order_id'))
            if sale is None or row.collection == 'payments' and (terms is None or not terms.components):
                return None
            parts = terms.components if row.collection == 'payments' else {_LINE[row.collection]: scope.part(row)}
            for kind, amount in sorted(parts.items()):
                if amount:
                    key = f'{batch}/{row.key}/{kind}'
                    lines.append(_row('settlement_lines', key, credit, line_id=key, settlement_id=batch, merchant_id=credit.merchant_id,
                                      provider_code=partner, channel_order_ref=sale.get('channel_order_ref'), line_type=kind, amount_vnd=amount,
                                      provider_txn_id=row.get('provider_txn_id') if row.collection == 'payments' else None))
    collections = {**snapshot.collections, 'bank_statement': tuple(row for rows in bank.values() for row in rows),
                   'settlements': (*snapshot.records('settlements'), *settlements),
                   'settlement_lines': (*snapshot.records('settlement_lines'), *lines)}
    return replace(snapshot, collections=collections), assumed


def payments_of(scope, pairs) -> frozenset | None:
    """A stated hypothesis as links this run understands. None when it names a used credit or something already paid."""
    plan = set()
    for source, target in ((item['source'], item['target']) for item in pairs):
        if target.startswith('sales_orders:'):
            waiting = [ref for ref, row in scope.records.items() if row.collection == 'payments'
                       and row.get('order_id') == target.split(':', 1)[1] and scope.part(row)]
            target = waiting[0] if len(waiting) == 1 else target
        row = scope.records.get(target)
        if (not source.startswith('bank_statement:') or not scope.is_free_credit(source.split(':', 1)[1])
                or row is None or not scope.part(row) or not scope.can_pay(scope.records[source], row)):
            return None
        plan.add((source, target))
    return frozenset(plan)


def recheck(scope, plan, rest_vnd: int = 0) -> dict:
    """Run the reconciliation again with this match and report what changed, order by order. ``rest_vnd`` stays unallocated."""
    ctx = scope._ctx
    built = _what_if(scope, plan)
    if built is None:
        return dict(status='not_possible', problems=['no_contract_terms'], orders=[], touched=[])
    snapshot, assumed = built
    index = build_index(snapshot, frozenset(term.provider_code for term in ctx.policy.contracts), ctx.engine_config, assumed)
    trial = replace(ctx, snapshot=snapshot)
    result = diagnose(trial, ctx.policy, index, assess_capabilities(ctx.snapshot, ctx.as_of_date))
    problems = ['books_do_not_balance'] if check_integrity(snapshot, index, result) else []
    paid = {source: scope.records[source].get('amount_vnd') for source, _ in plan}
    if sum(paid.values()) - rest_vnd != sum(scope.part(scope.records[target]) for target in {target for _, target in plan}):
        problems.append('totals_differ')
    if index.unbalanced_settlements - scope._index.unbalanced_settlements:
        problems.append('payout_differs_from_contract')
    before, after = ({row.order_id: row for row in rows} for rows in (scope._release.orders, result.orders))
    share = defaultdict(int)
    for _, target in {(None, target) for _, target in plan if target.startswith('payments:')}:
        row = scope.records[target]
        share[row.get('order_id')] += scope.part(row)
    orders, touched = [], []
    for order_id, old in before.items():
        new = after[order_id]
        change = dict(order=f'sales_orders:{order_id}', before=old.primary_code, after=new.primary_code,
                      received_before_vnd=old.attributed_receipt_vnd, received_after_vnd=new.attributed_receipt_vnd,
                      open_before_vnd=old.open_exposure_vnd, open_after_vnd=new.open_exposure_vnd)
        if order_id in share:
            orders.append(change)
            if (new.attributed_receipt_vnd or 0) - (old.attributed_receipt_vnd or 0) != share[order_id] or new.money_state == 'unknown':
                problems.append('order_still_open')
        elif old.primary_code != new.primary_code or old.open_exposure_vnd != new.open_exposure_vnd:
            touched.append(change)
            if (new.open_exposure_vnd or 0) > (old.open_exposure_vnd or 0):
                problems.append('other_order_worse')
    return dict(status='fails' if problems else 'closes', problems=sorted(set(problems)), orders=orders, touched=touched)


def named_codes(scope, source: str) -> dict[str, str]:
    """Orders whose full code the credit writes out, with the digits as written."""
    written = set(re.findall(r'\d{3,}', scope.records[source].get('description') or ''))
    codes = {row.key: re.sub(r'\D', '', row.get('channel_order_ref') or '') for row in scope.records.values()
             if row.collection == 'sales_orders'}
    return {order: code for order, code in codes.items() if code in written}


def signs(scope, plan) -> dict:
    """What the records write about one way, laid side by side so that ways can be compared. Code reads codes, not meaning."""
    paid = {scope.records[target].get('order_id') for _, target in plan}
    named = {order for source, _ in plan for order in named_codes(scope, source)}
    tickets = [ref for ref, row in scope.records.items() if row.collection == 'ops_tickets' and row.get('order_id') in paid]
    found = dict(named=[f'sales_orders:{key}' for key in sorted(named & paid)],
                 named_elsewhere=[f'sales_orders:{key}' for key in sorted(named - paid)], tickets=sorted(tickets))
    if not named and nearly_named(scope, plan):
        found['nearly_named'] = True
    return {key: value for key, value in found.items() if value}


def hypotheses(scope) -> dict:
    """Every way the free money can pay these orders in full, each one reconciled. The investigator chooses with evidence."""
    plans = sorted(plans_for_case(scope), key=lambda plan: (len(plan), sorted(plan)))
    ways = [dict(links=[f'{source} -> {target}' for source, target in sorted(plan)], reconciles=recheck(scope, plan)['status'], **signs(scope, plan))
            for plan in plans[:MAX_TRIED]]
    listed = ways if len(ways) <= MAX_LISTED else sorted(ways, key=lambda way: way['reconciles'] != 'closes')[:MAX_LISTED]
    # A shortened list says so: silence would read as "there is no other way".
    more = dict(also_possible=len(plans) - len(listed)) if len(plans) > len(listed) else {}
    return dict(how_to_read=HOW_TO_READ, ways=listed, **more) if ways else {}


def rest_of(scope, plan) -> int:
    """What the credits of this plan bring above the orders it pays."""
    return sum(scope.records[ref].get('amount_vnd') for ref in {source for source, _ in plan}) - sum(
        scope.part(scope.records[ref]) for ref in {target for _, target in plan})


def rest_hypotheses(scope) -> dict:
    """Credits that pay an order of this case and bring more, each one reconciled. Shown apart from the ways that agree to the dong."""
    ways = [dict(links=[f'{source} -> {target}' for source, target in plan], left_vnd=rest_of(scope, plan), **signs(scope, plan))
            for plan in with_rest(scope)[:MAX_TRIED] if recheck(scope, plan, rest_of(scope, plan))['status'] == 'closes']
    ways.sort(key=lambda way: (not way.get('named'), not way.get('nearly_named'), way['links']))
    more = dict(also_possible=len(ways) - MAX_WITH_REST) if len(ways) > MAX_WITH_REST else {}
    return dict(how_to_read=REST_HOW_TO_READ, ways=ways[:MAX_WITH_REST], **more) if ways else {}


def singled_out(scope) -> tuple[tuple[str, str], ...] | None:
    """The only way that closes and pays every order the credit names, or else almost names. None when no way or several ways do."""
    own = {order.order_id for order in scope.orders}
    fits, near = [], []
    for plan in plans_for_case(scope)[:MAX_TRIED]:
        found = signs(scope, plan)
        if ((found.get('named') and not found.get('named_elsewhere') or found.get('nearly_named'))
                and own & {scope.records[target].get('order_id') for _, target in plan}
                and recheck(scope, plan)['status'] == 'closes'):
            (fits if found.get('named') else near).append(tuple(sorted(plan)))
    fits = fits or near
    return fits[0] if len(fits) == 1 else None


def reconcile_all(scope, links, rest_vnd: int = 0) -> dict:
    """The proposed match and every other way to use the same money, each reconciled on its own.

    When another way closes too, reconciling cannot choose between them and the wording or the clock has to.
    """
    plan = frozenset(links)
    others = [] if rest_vnd else [other for other in plans_for_case(scope) if other != plan]
    tried = others[:MAX_TRIED]
    return dict(recheck(scope, plan, rest_vnd), others_tried=len(tried), others_left=len(others) - len(tried),
                others_close=sum(recheck(scope, other)['status'] == 'closes' for other in tried))
