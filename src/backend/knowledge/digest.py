"""Fit a shop's confirmed lessons into the investigator's briefing. Originals are never changed or removed."""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
import json
import re

from backend.agents.gemini_decision import DecisionError, score_checks
from backend.agents.llm import LLM
from backend.agents.people import fold
from backend.agents.prompts import load_prompt
from backend.agents.runner import run_agent
from backend.governance.decision_review import REVIEW_AT, mode as decision_mode
from backend.shared_state.zones import ZoneStore

from .storage import ZONE, identity, save

DIGEST = 'memory_digest'
MEMORY_CHARS = 3000
_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['lines'], 'properties': {'lines': {
    'type': 'array', 'minItems': 1, 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['ids', 'statement'], 'properties': {
            'ids': {'type': 'array', 'minItems': 1, 'items': {'type': 'string'}},
            'statement': {'type': 'string', 'minLength': 1, 'maxLength': 1200}}}}}}
_QUESTIONS = {
    'meaning_changed': 'Does any line in "short" give a sign a different meaning, or a wider use, than "lessons" does?',
    'condition_lost': 'Is a condition or exception stated in "lessons" missing from "short"?'}


def size(lines: Sequence[Mapping]) -> int:
    return sum(len(row['statement']) for row in lines)


def _marks(text: str) -> tuple[set, set]:
    """What a reader can look up: quoted signs, and anything with a digit."""
    return ({fold(sign).strip() for sign in re.findall(r'["“]([^"”]+)["”]', text)},
            {fold(word) for word in re.findall(r'\w*\d\w*', text)})


def faithful(lessons: Mapping[str, str], lines: Sequence[Mapping]) -> bool:
    if Counter(key for row in lines for key in row['ids']) != Counter(list(lessons)):
        return False
    # Compare line by line, so a sign cannot move to a lesson that never mentioned it.
    return all(_marks(row['statement']) == tuple(
        set().union(*part) for part in zip(*(_marks(lessons[key]) for key in row['ids']))) for row in lines)


def _same_meaning(lessons: Mapping[str, str], lines: Sequence[Mapping]) -> bool:
    if decision_mode() == 'off':
        return False
    try:
        scores = score_checks(json.dumps(dict(lessons=lessons, short=list(lines)), ensure_ascii=False), _QUESTIONS)
    except DecisionError:
        return False
    return max(scores.values()) < REVIEW_AT


def _shorten(store: ZoneStore, merchant_id: str, items: Sequence[Mapping], llm: LLM | None, mode: str) -> list | None:
    lessons = {item['item_id']: item['statement'] for item in items}
    key = identity('DIG', sorted((item['item_id'], item['version']) for item in items))
    if kept := store.get(ZONE, DIGEST, merchant_id, key):
        return kept['lines']
    if mode == 'off':
        return None
    result = run_agent(load_prompt('memory', 1), merchant_id=merchant_id, context=dict(
        merchant_id=merchant_id, lessons=lessons), schema=_SCHEMA, fallback=lambda reason: {}, llm=llm, mode=mode, timeout=40)
    lines = result.payload.get('lines') if result.source == 'ai' else None
    if (not lines or size(lines) >= size(items) or not faithful(lessons, lines) or not _same_meaning(lessons, lines)):
        return None
    save(store, DIGEST, merchant_id, key, dict(lines=lines))
    return lines


def memory_lines(store: ZoneStore, merchant_id: str, items: Sequence[Mapping], llm: LLM | None, mode: str,
                 budget: int = MEMORY_CHARS) -> tuple[list[dict], int]:
    """Lines for the briefing, best proven first, and how many lessons did not fit.

    Within the budget every lesson is given as written. Beyond it, a checked shorter version is used. If that is
    unavailable or still too long, the most proven lessons stay and the rest remain searchable.
    """
    uses = {item['item_id']: item.get('confirmed_uses', 0) for item in items}
    lines = [dict(ids=[item['item_id']], statement=item['statement']) for item in items]
    if size(lines) > budget:
        lines = _shorten(store, merchant_id, items, llm, mode) or lines
    lines = sorted(({**row, 'confirmed_uses': sum(uses[key] for key in row['ids'])} for row in lines),
                   key=lambda row: -row['confirmed_uses'])
    kept, used = [], 0
    for row in lines:
        if used + len(row['statement']) <= budget:
            kept.append(row)
            used += len(row['statement'])
    return kept, len(items) - sum(len(row['ids']) for row in kept)
