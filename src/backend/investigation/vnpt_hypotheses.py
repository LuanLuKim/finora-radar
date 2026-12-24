"""Optional model suggestions for the open explanations of one incident. Code keeps every decision and every amount."""
from __future__ import annotations

import json

from backend.agents.llm import LLMError, OpenAICompatibleLLM, ai_mode
from backend.agents.prompts import load_prompt
from backend.agents.schema import schema_issue

SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['hypotheses'], 'properties': {'hypotheses': {
    'type': 'array', 'maxItems': 6, 'items': {'type': 'object', 'additionalProperties': False,
        'required': ['hypothesis_id', 'evidence_ids', 'reason'], 'properties': {
            'hypothesis_id': {'type': 'string', 'maxLength': 60},
            'evidence_ids': {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': {'type': 'string', 'maxLength': 80}},
            'reason': {'type': 'string', 'minLength': 1, 'maxLength': 400}}}}}}


def _parse(content) -> dict:
    text = (content or '').strip()
    if text.startswith('```'):
        text = text.strip('`').removeprefix('json').strip()
    return json.loads(text)


def suggest(question: str, hypotheses: dict[str, str], read: list[dict], *, llm=None, mode: str | None = None,
            timeout: float = 20.0) -> dict:
    """``read`` holds only documents the user may see and has opened: evidence_id, title, content."""
    mode = mode or ai_mode()
    none = dict(mode=mode, model=None, suggestions=[], rejected=0, reason=None)
    if mode != 'live':
        return dict(none, mode='off', reason='MODEL_OFF')
    if not read:
        return dict(none, reason='NOTHING_READ')
    llm = llm or OpenAICompatibleLLM.from_env()
    if llm is None:
        return dict(none, reason='MODEL_NOT_CONFIGURED')
    prompt = load_prompt('vnpt-investigation')
    body = dict(question=question, hypotheses=hypotheses, documents=read)
    none.update(model=llm.model, prompt_version=prompt.prompt_version)
    try:
        answer = _parse(llm.complete('vnpt-investigation', [
            {'role': 'system', 'content': prompt.system},
            {'role': 'user', 'content': json.dumps(body, ensure_ascii=False)}], [], timeout=timeout).get('content'))
    except (LLMError, TimeoutError):
        return dict(none, reason='MODEL_UNAVAILABLE')
    except (ValueError, TypeError, AttributeError):
        return dict(none, reason='MALFORMED_ANSWER')
    if schema_issue(answer, SCHEMA):
        return dict(none, reason='MALFORMED_ANSWER')
    known = {row['evidence_id'] for row in read}
    kept = [row for row in answer['hypotheses'] if row['hypothesis_id'] in hypotheses and set(row['evidence_ids']) <= known]
    return dict(none, suggestions=kept, rejected=len(answer['hypotheses']) - len(kept))
