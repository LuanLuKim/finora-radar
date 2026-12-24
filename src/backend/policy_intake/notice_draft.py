"""Turn the text of one partner notice into draft fields. Missing or doubtful fields stay empty for a person to fill."""
from __future__ import annotations

import re
import unicodedata
from datetime import date

REQUIRED = ('partner_id', 'rail', 'prefix', 'effective_from')
_RAILS = (('VIETQR', r'\bviet\s*qr\b|\bkênh\s+qr\b'), ('CARD', r'\bthẻ\b'))
_DATE = r'(\d{1,2})[/-](\d{1,2})[/-](\d{4})'


def _find(pattern: str, text: str) -> list[re.Match]:
    return list(re.finditer(pattern, text, re.IGNORECASE))


def _sentence(text: str, match: re.Match) -> str:
    start = max(text.rfind('\n', 0, match.start()), text.rfind('. ', 0, match.start())) + 1
    stops = [i for i in (text.find('\n', match.end()), text.find('. ', match.end())) if i >= 0]
    return text[start:min(stops) if stops else len(text)].strip()


def _dates(pattern: str, text: str) -> tuple[list[str], list[re.Match]]:
    found, places = [], []
    for match in _find(pattern + _DATE, text):
        day, month, year = map(int, match.groups()[-3:])
        try:
            found.append(date(year, month, day).isoformat())
            places.append(match)
        except ValueError:
            return [], [match]
    return found, places


def parse_notice(text: str, source_ref: str) -> dict:
    if not isinstance(text, str) or not text.strip() or len(text) > 20_000:
        raise ValueError('notice text is empty or too long')
    text = unicodedata.normalize('NFC', text)
    fields, excerpts, doubts = {}, {}, []

    def take(name, values, matches):
        unique = list(dict.fromkeys(values))
        if len(unique) == 1:
            fields[name], excerpts[name] = unique[0], _sentence(text, matches[0])
        else:
            fields[name] = None
            if matches:
                excerpts[name] = _sentence(text, matches[0])
            doubts.append(dict(field=name, reason='CONFLICT' if len(unique) > 1 else 'INVALID' if matches else 'MISSING'))

    found = _find(r'đối tác\s*:?\s*([A-Z][A-Z0-9]{1,15})\b', text)
    take('partner_id', [m[1].upper() for m in found], found)
    # An exclusion names a rail too, so only sentences that state where the change applies count.
    applies = [m for m in _find(r'[^\n.]*\báp dụng\b[^\n.]*', text) if not re.search(r'không\s+áp\s+dụng', m[0], re.IGNORECASE)]
    rails = [(code, m) for m in applies for code, pattern in _RAILS if re.search(pattern, m[0], re.IGNORECASE)]
    take('rail', [code for code, _ in rails], [m for _, m in rails])
    found = _find(r'tiền tố\s*["“”\']\s*([^"“”\'\s]{1,16})\s*["“”\']', text)
    take('prefix', [m[1] for m in found], found)
    take('effective_from', *_dates(r'(?:từ|hiệu lực)\s+(?:ngày\s+)?', text))
    ends, places = _dates(r'(?:đến hết|đến)\s+(?:ngày\s+)?', text)
    fields['effective_to'] = ends[0] if len(set(ends)) == 1 else None
    if places and fields['effective_to'] is None:
        doubts.append(dict(field='effective_to', reason='CONFLICT' if ends else 'INVALID'))
    exclusions = [m[0].strip() for m in _find(r'[^\n.]*không\s+áp\s+dụng[^\n.]*', text)]
    return dict(kind='strip_prefix_once', fields=fields, excerpts=excerpts, exclusions=exclusions, doubts=doubts,
                source_ref=source_ref, excerpt=' '.join(dict.fromkeys(excerpts.values()))[:1000],
                needs_confirmation=True, ready=not any(d['field'] in REQUIRED for d in doubts))
