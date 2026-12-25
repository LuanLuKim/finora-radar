"""Order codes a payer mistyped or a bank cut short. RapidFuzz (MIT) measures how close the text comes to each code.

A close code alone is weak: neighbouring orders have neighbouring codes. So it is only read next to a way that already pays the orders to the
dong, and only when no other order of the case comes closer. The result is a hint for the investigator and the accountant, never a match.
"""
from __future__ import annotations

import re

from rapidfuzz import fuzz

from backend.financial_intelligence.order_codes import squeeze

NEAR_VERSION = 'near-codes-v1'
NEAR = 75     # chosen on seeds 5101 and 5102, judged on others: results/2026-12-25-truy-vet


def _take(code: str, texts: list[str]) -> tuple[float, list[str]]:
    """How close the texts come to this code, and the texts without the piece that did."""
    at, best = max(((n, fuzz.partial_ratio_alignment(code, text)) for n, text in enumerate(texts) if text), key=lambda x: x[1].score, default=(0, None))
    if best is None:
        return 0, texts
    return best.score, [*texts[:at], texts[at][:best.dest_start] + ' ' + texts[at][best.dest_end:], *texts[at + 1:]]


def nearly_named(scope, plan) -> bool:
    """Every order this way pays is almost written out by its credits, and no order it leaves out is written more closely.

    One piece of text speaks for one order: the code of a neighbour is always a slip away from the code that was meant.
    """
    texts = [text for source in sorted({source for source, _ in plan}) if (text := squeeze(scope.records[source].get('description') or ''))]
    paid = {scope.records[target].get('order_id') for _, target in plan if target.startswith('payments:')}
    codes = {row.key: squeeze(row.get('channel_order_ref') or '') for row in scope.records.values() if row.collection == 'sales_orders'}
    codes = {order: code for order, code in codes.items() if re.search(r'\d', code)}
    if not texts or not paid or not paid <= codes.keys():
        return False
    for order in sorted(paid):                              # codes written in full are settled first
        if any(codes[order] in text for text in texts):
            _, texts = _take(codes[order], texts)
            paid = paid - {order}
    rivals = max((_take(code, texts)[0] for order, code in codes.items() if order not in paid), default=0)
    weakest = 100.0
    for order in sorted(paid, key=lambda order: -_take(codes[order], texts)[0]):
        score, texts = _take(codes[order], texts)
        weakest = min(weakest, score)
    return weakest >= NEAR and (rivals <= weakest or not paid)
