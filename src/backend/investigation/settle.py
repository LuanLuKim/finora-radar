"""Put every way the money fits side by side, each one reconciled again, and name the one record that tells them apart.

Runs on code alone, with or without a model. It picks nothing: it says what each answer of the partner or the payer
would mean, so one reply closes the question.
"""
from __future__ import annotations

from itertools import combinations

from .recheck import recheck
from .simulation import _money
from .ways import MAX_ORDERS, Links, plans_for_case

SETTLE_VERSION = 'settle-v2'
MAX_WAYS = 30   # the screen folds away all but the first six
CARRIER_KINDS = ('cod_shipments',)


def _code(scope, ref: str) -> str:
    """The number the other side prints on its own paper: a tracking number for a carrier, else the order code."""
    order = scope.records[ref].get('order_id')
    parcel = next((row.get('tracking_no') for row in scope.records.values()
                   if row.collection in CARRIER_KINDS and row.get('order_id') == order), None)
    sale = scope._index.orders.get(order)
    return parcel or (sale.get('channel_order_ref') if sale else None) or order


def _way(scope, plan: Links) -> dict:
    targets = sorted({target for _, target in plan})
    paid = [ref for ref in targets if scope.part(scope.records[ref]) > 0]
    less = [ref for ref in targets if ref not in paid]
    tell = ', '.join(_code(scope, ref) for ref in paid)
    if less:
        tell += ' và trừ ' + ', '.join(_code(scope, ref) for ref in less)
    return dict(orders=[f"sales_orders:{scope.records[ref].get('order_id')}" for ref in paid],
                taken_off=[dict(ref=ref, amount_vnd=-scope.part(scope.records[ref])) for ref in less],
                pairs=[list(pair) for pair in sorted(plan)], tell=tell, reconciles=recheck(scope, plan)['status'])


def _holder(scope, credit) -> tuple[str, str]:
    partner = scope.partner_of(credit)
    if partner is None:
        return 'payer', 'người chuyển'
    carrier = any(row.collection in CARRIER_KINDS and row.get('carrier') == partner for row in scope.records.values())
    return ('carrier' if carrier else 'platform'), partner


def _question(scope, credits, ways: int, gap: dict | None) -> tuple[str, str]:
    holder, name = _holder(scope, credits[0])
    money = ' và '.join(f"{_money(row.get('amount_vnd'))} ngày {row.get('booking_date'):%d/%m}" for row in credits)
    if gap:
        what = f"nếu trả cho {gap['tell']} thì còn {'thiếu' if gap['missing_vnd'] > 0 else 'thừa'} {_money(abs(gap['missing_vnd']))} chưa có chứng từ"
        return holder, (f'Hỏi người chuyển về khoản {money}: {what}.' if holder == 'payer' else
                        f'Xin {name} bảng kê của khoản {money}: {what}.')
    if holder == 'payer':
        return holder, f'Hỏi người chuyển khoản {money} trả cho đơn nào, hoặc xin biên lai có mã đơn.'
    return holder, f'Xin {name} bảng kê của khoản {money}. Bảng kê ghi mã nào thì chọn cách đó.'


def _gap(scope, own: set[str]) -> tuple[object, dict] | None:
    """The nearest full payment to a credit that fits nothing, and the đồng no record explains."""
    found = []
    due = {ref: part for ref, row in scope.records.items() if row.collection == 'payments' and (part := scope.part(row))}
    for credit in scope.records.values():
        if credit.collection != 'bank_statement' or not scope.is_free_credit(credit.key):
            continue
        amount, partner = credit.get('amount_vnd'), scope.partner_of(credit)
        mine = [ref for ref in due if scope.can_pay(credit, scope.records[ref])]
        # Only a partner nets things off a batch. A customer who is far off is probably paying for something else.
        for group in (group for size in range(1, MAX_ORDERS + 1 if partner else 2) for group in combinations(sorted(mine), size)):
            missing = sum(due[ref] for ref in group) - amount
            if own & set(group) and (missing > 0 if partner else 0 < abs(missing) <= amount // 5):
                found.append((abs(missing), len(group), group, credit, missing))
    if not found:
        return None
    _, _, group, credit, missing = min(found, key=lambda item: (item[0], item[1], item[2]))
    return credit, dict(orders=[f"sales_orders:{scope.records[ref].get('order_id')}" for ref in group],
                        missing_vnd=missing, tell=', '.join(_code(scope, ref) for ref in group))


def settling(scope, accepted: list[dict] = ()) -> dict | None:
    """The rivals of a proposal, or the open choice with the record that settles it. None when there is nothing to choose."""
    own = {row.ref.short() for row in scope.records.values() if row.collection == 'payments'
           and row.get('order_id') in {order.order_id for order in scope.orders}}
    chosen = frozenset((link['source'], link['target']) for group in accepted for link in group['links'])
    plans = plans_for_case(scope)
    groups: dict[frozenset, list[Links]] = {}
    for plan in plans:
        groups.setdefault(frozenset(source for source, _ in plan), []).append(plan)
    if not groups:
        found = _gap(scope, own)
        if chosen or found is None:
            return None
        credit, gap = found
        holder, ask = _question(scope, [credit], 0, gap)
        return dict(credits=[credit.ref.short()], ways=[], total=0, chosen=None, gap=gap, holder=holder, ask=ask)
    # The credits the proposal used, else the group with most rivals: that is where a reader needs help.
    used = max(groups, key=lambda refs: (any(plan <= chosen for plan in groups[refs]), len(groups[refs]), sorted(refs)))
    rows = sorted(groups[used], key=lambda plan: (not plan <= chosen, not own & {target for _, target in plan}, sorted(plan)))
    picked = bool(chosen) and rows[0] <= chosen
    if len(rows) == 1 and picked:
        return None
    holder, ask = _question(scope, [scope.records[ref] for ref in sorted(used)], len(rows), None)
    return dict(credits=sorted(used), ways=[_way(scope, plan) for plan in rows[:MAX_WAYS]], total=len(rows),
                chosen=0 if picked else None, gap=None, holder=holder, ask='' if picked else ask)
