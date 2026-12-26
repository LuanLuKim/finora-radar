"""Every way the free money can pay the open orders of a case, to the đồng. Code lists them; wording has to choose."""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from .simulation import _NEEDED, _money

MAX_ORDERS, MAX_TAKEN_OFF, MAX_COMBINED = 3, 2, 4
WAYS_VERSION = 'ways-v3'

Links = frozenset  # of (credit ref, ref of what it pays or what was taken off it)


def options(scope) -> dict[frozenset, list[Links]]:
    """Every way free credits can pay open orders in full, grouped by the credits used."""
    credits = [row for row in scope.records.values() if row.collection == 'bank_statement' and scope.is_free_credit(row.key)]
    parts = {row.ref.short(): part for row in scope.records.values() if (part := scope.part(row))}
    found = defaultdict(list)

    def fits(credit) -> tuple[list[str], list[str]]:
        mine = [ref for ref in parts if scope.can_pay(credit, scope.records[ref])]
        return [ref for ref in mine if parts[ref] > 0], [ref for ref in mine if parts[ref] < 0]

    for credit in credits:
        orders, taken = fits(credit)
        for paid in (group for size in range(1, MAX_ORDERS + 1) for group in combinations(orders, size)):
            for off in (group for size in range(MAX_TAKEN_OFF + 1) for group in combinations(taken, size)):
                if sum(parts[ref] for ref in (*paid, *off)) == credit.get('amount_vnd'):
                    found[frozenset({credit.ref.short()})].append(frozenset((credit.ref.short(), ref) for ref in (*paid, *off)))
    for ref in (ref for ref, part in parts.items() if part > 0):
        payers = [row for row in credits if scope.can_pay(row, scope.records[ref])]
        for group in (group for size in range(2, MAX_ORDERS + 1) for group in combinations(payers, size)):
            if sum(row.get('amount_vnd') for row in group) == parts[ref]:
                found[frozenset(row.ref.short() for row in group)].append(frozenset((row.ref.short(), ref) for row in group))
    return found


def with_rest(scope) -> list[Links]:
    """One customer transfer that pays one order of this case in full and brings more. Only when no set of orders takes the whole amount.

    The amount proves nothing here, so the words have to. The rest is never explained by code or model: it waits for the accountant.
    """
    own = {order.order_id for order in scope.orders}
    whole = {source for used in options(scope) for source in used}
    credits = [(ref, row) for ref, row in scope.records.items() if row.collection == 'bank_statement' and ref not in whole
               and scope.is_free_credit(row.key) and scope.partner_of(row) is None]
    bills = [(ref, row, scope.part(row)) for ref, row in scope.records.items() if row.collection == 'payments'
             and row.get('order_id') in own and scope.partner_of(row) is None]
    return [frozenset({(source, target)}) for source, credit in sorted(credits, key=lambda x: x[0]) for target, bill, due in bills
            if due and credit.get('amount_vnd') > due and scope.can_pay(credit, bill)]


def plans_for_case(scope) -> list[Links]:
    """Every use of a credit that could pay an order of this case, with the other uses of the same credit."""
    own = {row.ref.short() for row in scope.records.values() if row.collection == 'payments'
           and row.get('order_id') in {order.order_id for order in scope.orders}}
    found = options(scope)
    credits = {source for plans in found.values() for plan in plans if own & {target for _, target in plan} for source, _ in plan}
    return [plan for used, plans in found.items() if used & credits for plan in plans]


def combined_trials(scope) -> list[dict]:
    """What the matching rule does not try: merged and split payments, and a partner payout without a statement.

    Each row has the shape of a simulation result.
    """
    rows, groups = [], defaultdict(list)
    for plan in plans_for_case(scope):
        groups[frozenset(source for source, _ in plan)].append(plan)
    for credits, plans in groups.items():
        for plan in plans:
            targets = {target for _, target in plan}
            orders = {ref for ref in targets if ref.startswith('payments:')}
            payout = any(scope.partner_of(scope.records[ref]) for ref in orders)
            if len(plan) == 1 and not payout:
                continue
            total = sum(scope.records[ref].get('amount_vnd') for ref in credits)
            shape = (f'Một khoản trả {len(orders)} đơn' if len(orders) > 1 else f'{len(credits)} khoản trả một đơn'
                     if len(credits) > 1 else 'Một khoản trả một đơn')
            if targets - orders:
                shape += f', đối tác đã trừ {len(targets - orders)} khoản hoàn hoặc cước hàng trả'
            after_fee = ' sau phí của đối tác' if payout else ''
            others = len(plans) - 1
            rows.append(dict(
                basis='simulation_only', mode='combined', outcome='ambiguous' if others else 'unique', unique=not others,
                summary=f'{shape}, tổng bằng nhau đến từng đồng{after_fee}. ' + (
                    f'Còn {others} cách khác cùng đủ tiền, cần chữ trong chứng từ để chọn.' if others else
                    'Vẫn cần chữ trong chứng từ nói rõ khoản này trả cho đơn nào.'),
                pairs=[dict(source=source, target=target, status='feasible', reasons=['sums_agree'],
                            text=f'Nằm trong nhóm có tổng {_money(total)}.') for source, target in sorted(plan)],
                conflicts=[], rejected=[], alternatives=[[list(pair) for pair in sorted(other)] for other in plans if other != plan][:MAX_COMBINED],
                truncated=len(plans) > MAX_COMBINED + 1, before=dict(open_vnd=total, unallocated_vnd=total),
                after=dict(open_vnd=0, unallocated_vnd=0), needed=[_NEEDED['ambiguous']] if others else []))
    return rows[:MAX_COMBINED]
