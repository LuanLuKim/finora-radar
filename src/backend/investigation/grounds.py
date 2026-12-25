"""Equal sums can be a coincidence. An ordered rule set says what ties the money to the orders; when no rule does, the words are read.

The shape follows published reconciliation designs, no code or text was copied: Oracle Cash Management keeps its matching rules in an
ordered set with the most reliable reference first, and Oracle AutoMatch has a level between applying and refusing.
A rule here only names a reason, it forbids nothing. No list of phrases lives here: a separate reading compares the words with the orders,
and code only checks that its quote is really there. This step can take a proposal away, never add one.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from backend.agents.people import fold
from backend.agents.prompts import load_prompt
from backend.agents.runner import run_agent

from .case_file import TEXT_FIELD

GROUNDS_VERSION = 'grounds-v3'
SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['chi_ra_don', 'trich'],
          'properties': {'chi_ra_don': {'type': 'boolean'}, 'trich': {'type': 'string', 'maxLength': 200}}}
ORDER_FIELDS = ('order_ref', 'order_time', 'person', 'items', 'city', TEXT_FIELD)
LEFT_OPEN = 'Tổng tiền khớp nhưng chưa có dấu hiệu nào nói khoản này trả cho đơn nào. Cần hỏi người chuyển trước khi ghép.'


@dataclass(frozen=True)
class GroundRule:
    name: str
    holds: Callable[[dict], bool]


def _clue(*kinds: str) -> Callable[[dict], bool]:
    return lambda group: bool(set(kinds) & set(group['clues']))


# First rule that holds gives the reason. Order: what one side wrote for the other to match on, then who and when, then softer signs.
RULES = (
    GroundRule('order_code', _clue('order_code')),
    GroundRule('partner_statement', lambda group: group['after_fee']),          # priced with the contract before it gets here
    GroundRule('bill_time', _clue('clock')),
    GroundRule('sender_bought_all', lambda group: group['checks'].get('sender_bought_all', False)),
    GroundRule('near_code', _clue('near_code')),                                # one slip away, and the sums agree
    GroundRule('named_in_text', _clue('buyer_name', 'goods')),
    GroundRule('other_paper', _clue('ticket', 'order_note')),
)


def ground_of(group: dict, rules: tuple[GroundRule, ...] = RULES) -> str | None:
    return next((rule.name for rule in rules if rule.holds(group)), None)


def _points_at_orders(group: dict, tools, llm) -> bool:
    records = tools.allowed_records
    refs = dict.fromkeys([*(link['source'] for link in group['links']), *(item['ref'] for item in group['support'])])
    texts = [text for ref in refs if (text := records.get(ref, {}).get(TEXT_FIELD))]
    orders = [{name: value for name in ORDER_FIELDS if (value := records.get(ref, {}).get(name))}
              for ref in dict.fromkeys(link['order'] for link in group['links'])]
    lessons = [row['statement'] for row in tools.shop_memory()[0]]
    if not texts:
        return False
    answer = run_agent(load_prompt('payment-words'), merchant_id=tools.scope.case.merchant_id, context=dict(doan_chu=texts, don=orders, quy_uoc=lessons),
                       schema=SCHEMA, fallback=lambda reason: {}, llm=llm, mode='live', timeout=20.0, known_pii=tools.sensitive)
    if answer.source != 'ai' or not answer.payload['chi_ra_don']:
        return False
    quote = ' '.join(fold(answer.payload['trich']).split())
    return bool(quote) and any(quote in ' '.join(fold(text).split()) for text in texts)


def without_coincidences(report, tools, llm):
    """Leave money open when nothing but its sum ties it to the orders."""
    kept, dropped = [], []
    for group in report.trace['proposed_links']:
        ground = ground_of(group) or ('words_read' if _points_at_orders(group, tools, llm) else None)
        if ground:
            kept.append(dict(group, ground=ground))
        else:
            dropped += [dict(link, reason='only_sums_agree') for link in group['links']]
    if not dropped:
        return replace(report, trace={**report.trace, 'proposed_links': kept})
    return replace(report, trace={**report.trace, 'proposed_links': kept, 'coincidences_refused': dropped},
                   ai_assessment=report.ai_assessment if kept else 'insufficient',
                   explanation=report.explanation if kept else {audience: LEFT_OPEN for audience in report.explanation})
