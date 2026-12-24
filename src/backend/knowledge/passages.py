"""Find the clause or notice that applies: what this reader may see and what was in force on the day, then BM25.

Nothing here interprets a rule. The text always comes back exactly as it was stored.
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Mapping
from contextlib import closing
from datetime import date

MAX_TERMS = 40


def fold(text: str) -> str:
    """Lower case without accents, so that a query typed without them still matches."""
    plain = unicodedata.normalize('NFD', text.casefold().replace('đ', 'd'))
    return ''.join(c for c in plain if not unicodedata.combining(c))


def visible(rows: Iterable[Mapping], *, on: date, merchant_id: str, partner_id: str | None) -> list[Mapping]:
    day = on.isoformat()
    return [p for p in rows if p['valid_from'] <= day and (p['valid_to'] is None or day <= p['valid_to'])
            and p['merchant_id'] in (None, merchant_id) and p['partner_id'] in (None, partner_id)]


def _terms(query: str) -> list[str]:
    """Single words and pairs. Vietnamese words are often two syllables, so a pair says more than its halves."""
    words = re.findall(r'\w+', fold(query))[:MAX_TERMS]
    return [f'"{w}"' for w in dict.fromkeys(words)] + [f'"{a} {b}"' for a, b in dict.fromkeys(zip(words, words[1:]))]


def search(rows: Iterable[Mapping], query: str, *, on: date, merchant_id: str, partner_id: str | None, limit: int = 5) -> list[dict]:
    found, terms = visible(rows, on=on, merchant_id=merchant_id, partner_id=partner_id), _terms(query)
    if not found or not terms:
        return []
    # A few dozen passages: a fresh index per question cannot go stale and cannot hold a text the reader may not see.
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE VIRTUAL TABLE p USING fts5(body)')
        db.executemany('INSERT INTO p(rowid, body) VALUES (?, ?)', [(i, fold(f"{p['title']} {p['where']} {p['text']}")) for i, p in enumerate(found, 1)])
        hits = db.execute('SELECT rowid, bm25(p) FROM p WHERE p MATCH ? ORDER BY bm25(p), rowid LIMIT ?', (' OR '.join(terms), limit)).fetchall()
    return [dict(found[i - 1], score=round(-score, 3)) for i, score in hits]
