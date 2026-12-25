"""What the customer says they bought, read by the model from free text. It can make MEI doubt a table, never decide a case."""
from __future__ import annotations

import json
import unicodedata

from backend.agents.llm import LLMError, OpenAICompatibleLLM, ai_mode
from backend.agents.pii import REDACTED, mask_narrative
from backend.agents.prompts import load_prompt
from backend.agents.schema import schema_issue

SAYS = {'ONE': 'Khách nói chỉ có một khoản phải trả', 'TWO': 'Khách nói đã trả hai khoản khác nhau'}
LABELS = {'MOT': 'ONE', 'HAI': 'TWO', 'KHONG': None}
_TEXT = {'type': 'string', 'maxLength': 600}
_SHAPE = lambda **fields: {'type': 'object', 'additionalProperties': False, 'required': list(fields), 'properties': fields}
# Two short questions: asked together, the model read the first one worse (65 instead of 72 of 75 sentences).
COUNT = _SHAPE(khach_noi={'type': 'string', 'maxLength': 10}, trich=_TEXT)
REST = _SHAPE(tu_mau_thuan={'type': 'boolean'}, so_tien={'type': ['integer', 'null']}, trich_so_tien=_TEXT, da_hoan={'type': ['boolean', 'null']}, trich_hoan=_TEXT)
EMPTY = dict(says=None, quote='', unsure=False, amount_vnd=None, refunded=None, quotes={})


def _flat(text: str) -> str:
    return ' '.join(unicodedata.normalize('NFC', text).casefold().split())


def _ask(llm, name: str, shown: str, schema: dict, timeout: float) -> dict:
    content = (llm.complete(name, [{'role': 'system', 'content': load_prompt(name).system},
        {'role': 'user', 'content': json.dumps(dict(loi_khach=shown), ensure_ascii=False)}], [], timeout=timeout).get('content') or '')
    answer = json.loads(content[content.index('{'):content.rindex('}') + 1])
    if schema_issue(answer, schema):
        raise ValueError('unexpected shape')
    return answer


def read(text: str, *, llm=None, mode: str | None = None, timeout: float = 20.0) -> dict:
    """Claims, not facts. Each one stays empty unless it quotes words that are really in the text."""
    mode, none = mode or ai_mode(), dict(EMPTY, model=None, reason=None)
    if mode != 'live':
        return dict(none, reason='MODEL_OFF')
    llm = llm or OpenAICompatibleLLM.from_env()
    if llm is None:
        return dict(none, reason='MODEL_NOT_CONFIGURED')
    shown = mask_narrative(text)
    none.update(model=llm.model)
    if shown == REDACTED:
        return dict(none, reason='LOOKS_PERSONAL')
    try:
        first, rest = _ask(llm, 'mei-statement', shown, COUNT, timeout), _ask(llm, 'mei-claims', shown, REST, timeout)
    except (LLMError, TimeoutError):
        return dict(none, reason='MODEL_UNAVAILABLE')
    except (ValueError, TypeError, AttributeError):
        return dict(none, reason='MALFORMED_ANSWER')
    if first['khach_noi'] not in LABELS:
        return dict(none, reason='MALFORMED_ANSWER')
    real = lambda quote: bool(quote.strip()) and _flat(quote) in _flat(shown)
    says, quote, unsure = LABELS[first['khach_noi']], first['trich'].strip(), rest['tu_mau_thuan']
    if says and not real(quote):
        return dict(none, reason='QUOTE_NOT_FOUND')
    amount = rest['so_tien'] if rest['so_tien'] and rest['so_tien'] > 0 and real(rest['trich_so_tien']) else None
    refunded = rest['da_hoan'] if real(rest['trich_hoan']) else None
    quotes = {k: v for k, v, used in (('amount_vnd', rest['trich_so_tien'], amount), ('refunded', rest['trich_hoan'], refunded is not None)) if used}
    return dict(none, says=None if unsure else says, quote=quote if says and not unsure else '', unsure=unsure, amount_vnd=amount, refunded=refunded, quotes=quotes)
