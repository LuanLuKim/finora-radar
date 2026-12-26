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
from backend.common.canonical import digest

from .case_file import TEXT_FIELD

GROUNDS_VERSION = 'grounds-v5'
SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['chi_ra_don', 'trich'],
          'properties': {'chi_ra_don': {'type': 'boolean'}, 'trich': {'type': 'string', 'maxLength': 200}}}
WHICH = {'type': 'object', 'additionalProperties': False, 'required': ['don', 'trich'],
         'properties': {'don': {'type': 'string', 'maxLength': 2}, 'trich': {'type': 'string', 'maxLength': 200}}}
MAX_COMPARED = 6
ORDER_FIELDS = ('order_ref', 'order_time', 'person', 'items', 'city', TEXT_FIELD)
LEFT_OPEN = 'Tổng tiền khớp nhưng chưa có dấu hiệu nào nói khoản này trả cho đơn nào. Cần hỏi người chuyển trước khi ghép.'
REST_LEFT_OPEN = 'Khoản tiền về nhiều hơn tiền đơn và lời nhắn chưa đủ để biết trả cho đơn nào. Cần hỏi người chuyển trước khi ghép.'


@dataclass(frozen=True)
class GroundRule:
    name: str
    holds: Callable[[dict], bool]
    with_rest: bool = False              # still a reason when the credit brings more than the order costs


def _clue(*kinds: str) -> Callable[[dict], bool]:
    return lambda group: bool(set(kinds) & set(group['clues']))


# First rule that holds gives the reason. Order: what one side wrote for the other to match on, then who and when, then softer signs.
RULES = (
    GroundRule('order_code', _clue('order_code'), with_rest=True),
    GroundRule('partner_statement', lambda group: group['after_fee']),          # priced with the contract before it gets here
    GroundRule('bill_time', _clue('clock')),
    GroundRule('sender_bought_all', lambda group: group['checks'].get('sender_bought_all', False)),
    GroundRule('near_code', _clue('near_code')),                                # one slip away, and the sums agree
    GroundRule('named_in_text', _clue('buyer_name', 'goods')),
    GroundRule('other_paper', _clue('ticket', 'order_note')),
)


def ground_of(group: dict, rules: tuple[GroundRule, ...] = RULES) -> str | None:
    return next((rule.name for rule in rules if (rule.with_rest or not group.get('left_vnd')) and rule.holds(group)), None)


def _order(records: dict, ref: str) -> dict:
    return {name: value for name in ORDER_FIELDS if (value := records.get(ref, {}).get(name))}


def _copied(quote: str, texts: list[str]) -> bool:
    quote = ' '.join(fold(quote).split())
    return bool(quote) and any(quote in ' '.join(fold(text).split()) for text in texts)


def _picked_among(chosen: str, rivals: list[str], texts: list[str], lessons: list[str], records: dict, tools, llm) -> bool:
    """Lay the proposed order beside the ones of the same amount and ask which one the words mean.

    The reader is not told which order was proposed: shown alone, an order is easily read into the words.
    """
    if len(rivals) >= MAX_COMPARED:
        return False                                     # too many to compare fairly, so the words are not taken as enough
    names = dict(zip('ABCDEFGH', sorted([chosen, *rivals], key=lambda ref: digest([ref, texts]))))
    answer = run_agent(load_prompt('which-order', 1), merchant_id=tools.scope.case.merchant_id,
                       context=dict(doan_chu=texts, don={name: _order(records, ref) for name, ref in names.items()}, quy_uoc=lessons),
                       schema=WHICH, fallback=lambda reason: {}, llm=llm, mode='live', timeout=20.0, known_pii=tools.sensitive)
    return answer.source == 'ai' and names.get(answer.payload['don'].strip()) == chosen and _copied(answer.payload['trich'], texts)


def _points_at_orders(group: dict, tools, llm) -> bool:
    records = tools.allowed_records
    refs = dict.fromkeys([*(link['source'] for link in group['links']), *(item['ref'] for item in group['support'])])
    texts = [text for ref in refs if (text := records.get(ref, {}).get(TEXT_FIELD))]
    chosen = list(dict.fromkeys(link['order'] for link in group['links']))
    orders = [_order(records, ref) for ref in chosen]
    lessons = [row['statement'] for row in tools.shop_memory()[0]]
    if not texts:
        return False
    rivals = [ref for ref in group['checks'].get('rivals', ()) if ref in records and ref not in chosen]
    if len(chosen) == 1 and rivals:
        paid = [text for ref in dict.fromkeys(link['source'] for link in group['links']) if (text := records.get(ref, {}).get(TEXT_FIELD))]
        return bool(paid) and _picked_among(chosen[0], rivals, paid, lessons, records, tools, llm)
    answer = run_agent(load_prompt('payment-words', 2 if group.get('left_vnd') else 1), merchant_id=tools.scope.case.merchant_id, context=dict(doan_chu=texts, don=orders, quy_uoc=lessons),
                       schema=SCHEMA, fallback=lambda reason: {}, llm=llm, mode='live', timeout=20.0, known_pii=tools.sensitive)
    if answer.source != 'ai' or not answer.payload['chi_ra_don']:
        return False
    return _copied(answer.payload['trich'], texts)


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
                   explanation=report.explanation if kept else {
                       audience: REST_LEFT_OPEN if any(group.get('left_vnd') for group in report.trace['proposed_links']) else LEFT_OPEN
                       for audience in report.explanation})
