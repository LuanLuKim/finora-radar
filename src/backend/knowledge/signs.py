"""Whether a lesson has anything to say about a case. Code looks for the sign the lesson quotes, it does not ask the model.

A model names lessons it did not need: in results/2026-12-25-hoc-thich-nghi it cited an unrelated lesson in 21 of 24 cases.
"""
from __future__ import annotations

from collections.abc import Iterable
import re

from backend.agents.people import fold

SIGNS_VERSION = 'signs-v1'


def signs_of(statement: str) -> list[str]:
    """The words a lesson tells the reader to look for, as quoted in it."""
    return [sign for quote in re.findall(r'["“]([^"”]+)["”]', statement) if (sign := ' '.join(fold(quote).split()))]


def speaks_to(statement: str, texts: Iterable[str]) -> bool:
    """One quoted sign is written in these texts, as whole words."""
    written = [' '.join(fold(text).split()) for text in texts]
    return any(re.search(rf'(?<!\w){re.escape(sign)}(?!\w)', text) for sign in signs_of(statement) for text in written)
