"""Money a customer sent above the order it named: what the records say it may be for.

Two signs only, measured before they were written (results/2026-12-25-truy-vet, tien_du): the surplus is to the dong what one other open order of
the same sender costs, or the whole transfer is ten times its order. Anything else is for the customer to say. Nothing here moves money.
"""
from __future__ import annotations

from backend.financial_intelligence.matching import norm_name, open_transfers
from backend.financial_intelligence.named_transfers import small_surplus

SURPLUS_VERSION = 'surplus-v1'
SLIPPED_ZERO = 10


def explain(index, config, order_ids) -> list[dict]:
    """Large surpluses that touch these orders: the one that was paid, or the one the rest may be meant for."""
    paid, facts = index.paid_by(), []
    waiting = [p for p in open_transfers(index) if p.key not in paid]
    for key, extra in sorted(index.surplus.items()):
        credit, order = index.bank_lines[key], index.bank_order.get(key)
        due = credit.get('amount_vnd') - extra
        if small_surplus(config, due, extra):
            continue
        sender = norm_name(credit.get('counterparty'))
        fits = [p for p in waiting if sender and norm_name(p.get('payer_name')) == sender and p.get('amount_vnd') == extra]
        other = fits[0] if len(fits) == 1 else None
        if order not in order_ids and (other is None or index.pay_order.get(other.key) not in order_ids):
            continue
        sign = 'other_order' if other else 'slipped_zero' if credit.get('amount_vnd') == SLIPPED_ZERO * due else 'unknown'
        facts.append(dict(kind='surplus', sign=sign, amount_vnd=extra, due_vnd=due, order=order, other=index.pay_order.get(other.key) if other else None,
                          source_refs=[f'bank_statement:{key}', f'sales_orders:{order}', *([f'payments:{other.key}'] if other else [])]))
    return facts
