"""Draft fields of one payment receipt. A missing or doubtful field stays empty and a person fills or corrects it."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone

VN = timezone(timedelta(hours=7))
_DAY, _TIME = r'(?P<d>\d{1,2})[/-](?P<m>\d{1,2})[/-](?P<y>\d{4})', r'(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2}))?'
FIELDS = ('amount_vnd', 'at', 'txn_ref')


def _one(values: list):
    return values[0] if len(set(values)) == 1 else None


def parse_receipt(text: str) -> dict:
    if not isinstance(text, str) or len(text) > 20_000:
        raise ValueError('receipt text is too long')
    text = unicodedata.normalize('NFC', text)
    money = [int(re.sub(r'\D', '', m[1])) for m in re.finditer(r's[ốo]\s+ti[ềe]n[^\d\n]{0,20}(\d{1,3}(?:[.,]\d{3})+|\d{4,12})(?![\d.,])', text, re.IGNORECASE)]
    times = []
    for pattern in (_TIME + r'[^\d\n]{1,12}' + _DAY, _DAY + r'[^\d\n]{1,12}' + _TIME):
        for m in re.finditer(pattern, text):
            try:
                times.append(datetime(int(m['y']), int(m['m']), int(m['d']), int(m['H']), int(m['M']), int(m['S'] or 0), tzinfo=VN).isoformat())
            except ValueError:
                times.append(None)
    refs = [m[1] for m in re.finditer(r'm[ãa]\s+(?:giao\s+d[ịi]ch|tham\s+chi[ếe]u)\s*:?\s*([A-Z0-9][A-Z0-9_-]{2,39})', text, re.IGNORECASE)]
    return dict(amount_vnd=_one(money), at=_one(times), txn_ref=_one(refs))
