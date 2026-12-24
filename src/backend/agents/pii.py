"""Redact sandbox PII and unstructured source text at the model boundary."""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from .people import without_labels

REDACTED = '[redacted]'
_PRIVATE = re.compile(r'(?:buyer|customer|payer|recipient|sender|consignee|shipping|billing)'
                      r'(?:full)?(?:name|phone|mobile|address|email).*', re.I)
_PERSON_FIELDS = {'buyer', 'customer', 'payer', 'recipient', 'sender', 'consignee'}
# Source-system free text may hold names or addresses nobody can detect reliably: never shown to a model.
_SOURCE_TEXT = {'description', 'memo', 'latestnote', 'bankdescription', 'customernote', 'buyernote', 'freetext',
                'reasontext', 'failurereason', 'holdreason', 'symptom'}
# Text written inside Finora by a named person or by an agent that only saw masked input. Omitted at the model
# boundary by default; in 'scan' mode it is kept with known buyer values, phones and emails redacted.
_AUTHORED_TEXT = {'note', 'notes', 'statement', 'approvalnote', 'businessnote', 'narrative', 'explanation', 'what',
                  'rationalevi', 'reasonvi', 'checklistadditionsvi', 'draftmessagevi', 'tradeoffsvi',
                  'questionsforownervi', 'vpbanknotevi'}
_FREE_TEXT = _SOURCE_TEXT | _AUTHORED_TEXT
_EMAIL = re.compile(r'[\w.%+\-]+@[\w.\-]+\.[A-Za-z]{2,}')
_PHONE = re.compile(r'(?<![\w-])(?:\+?84[ .()-]*|0)(?:[0-9*xX][ .()-]*){8,10}[0-9*xX](?!\w)')


_SURNAMES = ('nguyễn', 'nguyen', 'trần', 'tran', 'lê', 'phạm', 'pham', 'hoàng', 'hoang', 'huỳnh', 'huynh',
             'phan', 'vũ', 'võ', 'đặng', 'bùi', 'bui', 'đỗ', 'ngô', 'dương', 'trương', 'truong', 'đinh', 'lương')
# The range À-Ỹ also holds lower-case letters, which made "ghi chú đơn" read as a person called Đơn.
_UPPER = 'A-Z' + ''.join(filter(str.isupper, map(chr, range(0xC0, 0x1EFA))))
_TITLE = rf'[{_UPPER}][a-zà-ỹđ]+'
_PART = (r'(?-i:[Pp]han\s+(?:con\s+(?:lai|thieu|no)|mem|chenh|lech|phi|cuoi|thieu|du|sau|truoc|dau|coc'
         r'|tien\s+(?:hang|con|don|coc|thieu|no|ship|du))\b)')
_PERSONAL = [
    re.compile(r'\b(?:lives? at|living at|sống tại|ở tại|địa chỉ|address)\b', re.I),
    re.compile(r'\b\d+[\w/-]*\s+(?:\w+\s+){0,4}?(?:street|st|road|rd|lane|drive|grove|court|avenue|ave|boulevard)\b',
               re.I),
    re.compile(r'\b(?:đường|phố|ngõ|ngách|hẻm|phường|quận|huyện|xã|thôn|ấp)\s+(?:số\s+)?[\wÀ-ỹ]', re.I),
    re.compile(rf'\b(?:anh|chị|chi|em|cô|(?<![Gg]hi )chú|bác|ông|bà|mr|mrs|ms|miss)\.?\s+{_TITLE}'),
    # "ghi chú Lan" may name a person; "ghi chú Combo B" names a code.
    re.compile(rf'\b[Gg]hi chú\s+{_TITLE}\b(?!\s+(?:[A-Z]\b|[A-Z]*\d))'),
    # Typed without accents, "phan" is also "phần": "tra truoc 1 phan tien hang" names nobody.
    re.compile(rf'\b(?!{_PART})(?:{"|".join(_SURNAMES)})\s+{_TITLE}', re.I),
]


def looks_personal(text: str) -> bool:
    """Heuristic for typed text that seems to name, locate or contact a person."""
    text = without_labels(text)
    return bool(_EMAIL.search(text) or _PHONE.search(text) or any(rule.search(text) for rule in _PERSONAL))


def _private(key: object) -> bool:
    name = re.sub(r'[^a-z0-9]', '', str(key).casefold())
    return name in _PERSON_FIELDS or bool(_PRIVATE.fullmatch(name)) or name.startswith((
        'phone', 'mobile', 'email', 'address', 'contactemail', 'fullname', 'contactphone', 'contactaddress'))

def mask_narrative(value: str, *, known_values: Iterable[str] = ()) -> str:
    """Keep text a named person wrote unless it looks personal; always redact known buyer values."""
    if not value or not value.strip():
        return ''
    return REDACTED if looks_personal(value) else mask_pii(value, known_values=known_values)


def _strings(value: object) -> set[str]:
    if isinstance(value, str):
        return {value.strip()} if value.strip() else set()
    if isinstance(value, Mapping):
        return set().union(*(_strings(item) for item in value.values()))
    if isinstance(value, (list, tuple)):
        return set().union(*(_strings(item) for item in value))
    return set()


def pii_values(value: object) -> set[str]:
    """Collect sensitive values to redact repeated occurrences in other fields."""
    if isinstance(value, Mapping):
        found = set()
        for key, item in value.items():
            if _private(key):
                found.update(_strings(item))
            elif isinstance(item, (Mapping, list, tuple)):
                found.update(pii_values(item))
        return found
    if isinstance(value, (list, tuple)):
        return set().union(*(pii_values(item) for item in value))
    return set()


def mask_pii(value: Any, *, known_values: Iterable[str] = (), authored: str = 'omit') -> Any:
    """Return a redacted JSON-shaped copy without changing the input.

    authored='omit' drops every free-text field (safest, the default). authored='scan' keeps Finora-authored
    text (notes, statements, explanations) with known buyer values, phones and emails redacted; source-system
    free text is still dropped. authored='guard' is 'scan' plus dropping any authored text that looks personal
    (used for human notes and for authored text sent to a model).
    """
    if authored not in ('omit', 'scan', 'guard'):
        raise ValueError("authored must be 'omit', 'scan' or 'guard'")
    sensitive = sorted(pii_values(value) | {item for item in known_values if item}, key=lambda item: (-len(item), item))
    repeats = re.compile('|'.join(re.escape(item) for item in sensitive), re.I) if sensitive else None

    def omit_narrative(item: Any) -> Any:
        if isinstance(item, Mapping):
            return {mask(key): omit_narrative(child) for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            return [omit_narrative(child) for child in item]
        return None if item is None else REDACTED

    def guard(item: Any) -> Any:
        if isinstance(item, str):
            return REDACTED if looks_personal(item) else mask(item)
        if isinstance(item, Mapping):
            return {mask(key): guard(child) for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            return [guard(child) for child in item]
        return mask(item)

    def mask(item: Any) -> Any:
        if isinstance(item, Mapping):
            output = {}
            for key, value in item.items():
                field = re.sub(r'[^a-z0-9]', '', str(key).casefold())
                if value is not None and _private(key):
                    safe = REDACTED
                elif authored == 'guard' and field in {'note', 'notes', 'approvalnote', 'businessnote'}:
                    safe = omit_narrative(value)
                elif field in _AUTHORED_TEXT and authored == 'scan':
                    safe = mask(value)
                elif field in _AUTHORED_TEXT and authored == 'guard':
                    safe = guard(value)
                elif field in _FREE_TEXT:
                    safe = omit_narrative(value)
                elif field == 'questionsforaccountant' and isinstance(value, (list, tuple)):
                    safe = [mask(child) if isinstance(child, Mapping) else omit_narrative(child) for child in value]
                else:
                    safe = mask(value)
                output[mask(key)] = safe
            return output
        if isinstance(item, (list, tuple)):
            return [mask(child) for child in item]
        if isinstance(item, str):
            item = repeats.sub(REDACTED, item) if repeats else item
            return _PHONE.sub(REDACTED, _EMAIL.sub(REDACTED, item))
        return item

    return mask(value)
