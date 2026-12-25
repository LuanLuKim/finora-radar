"""Order codes inside bank text: glued to other words, split by spaces or dashes, wrapped by the bank, or down to the number.

Cleaning both sides before comparing follows the published string handling of Oracle Receivables AutoMatch; no code was copied.
Nothing is guessed: a code that is mistyped or cut short is not read.
"""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field

MIN_DIGITS = 3        # a shorter mark is as likely a house number as an order code
MIN_BARE_DIGITS = 4   # a number without its letters needs more of them
LONG_CODE = 7         # long enough to be told apart when glued to a word, even with one letter in front
_SEP = r"[\s\-_./#:]{0,3}"
_BARE = re.compile(r"(?<![A-Z0-9])\d+(?![A-Z0-9])")


def clean(text: str) -> str:
    """Capitals without Vietnamese marks. Separators stay, they tell where a number ends."""
    text = unicodedata.normalize("NFD", text.upper()).replace("Đ", "D")
    return "".join(c for c in text if not unicodedata.combining(c))


def squeeze(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", clean(text))


def _shape(ref: str) -> str:
    """Pattern of every code written like this one: D digit, L letter, - a place where a separator may stand."""
    kinds = re.sub(r"[^DL]+", "-", "".join("D" if c.isdigit() else "L" if "A" <= c <= "Z" else "-" for c in clean(ref))).strip("-")
    return re.sub(r"^(L+)(?=D)", r"\1-", kinds)


def _pattern(shape: str) -> re.Pattern:
    body = "".join({"D": r"\d", "L": "[A-Z]", "-": _SEP}[c] for c in shape)
    letters = len(shape) - len(shape.lstrip("L"))
    before = "" if letters >= 2 or (letters and len(shape.replace("-", "")) >= LONG_CODE) else "(?<![A-Z0-9])"
    # DH1001A and DH1001-2 are other marks than DH1001, a word or a bank number after it is not part of the code.
    after = r"(?!\d|[A-Z](?![A-Z0-9])|[-/_]\d{1,2}(?!\d))" if shape.endswith("D") else "(?![A-Z0-9])"
    return re.compile(f"{before}(?=({body}){after})")


@dataclass(frozen=True)
class Reading:
    orders: frozenset[str] = frozenset()   # the whole code is there
    hints: frozenset[str] = frozenset()    # only its number, or a code the bank may have cut: needs the exact sum


@dataclass
class CodeReader:
    """The codes of one shop."""
    refs: dict[str, str]
    codes: dict[str, str] = field(init=False)
    numbers: dict[str, str] = field(init=False)
    marked: dict[str, str] = field(init=False)     # numbers the shop itself writes with a hash

    def __post_init__(self):
        full, digits, shapes = defaultdict(set), defaultdict(set), set()
        for ref, oid in self.refs.items():
            code = squeeze(ref)
            number = "".join(c for c in code if c.isdigit())
            if len(number) >= MIN_DIGITS and number != code:
                full[code].add(oid)
                shapes.add(_shape(ref))
            if len(number) >= MIN_BARE_DIGITS and re.fullmatch(r"[A-Z]*\d+", code):
                digits[number].add(oid)
        self.codes = {code: next(iter(oids)) for code, oids in full.items() if len(oids) == 1}
        self.numbers = {number: next(iter(oids)) for number, oids in digits.items() if len(oids) == 1}
        hashed = {squeeze(ref) for ref in self.refs if re.fullmatch(r"#\d+", ref.strip())}
        self.marked = {number: oid for number, oid in self.numbers.items() if number in hashed}
        self._written = {(squeeze(ref), clean(ref)) for ref in self.refs}
        self._patterns = [_pattern(s) for s in sorted(shapes)]
        self._sorted = sorted(full)

    def _longer(self, code: str) -> bool:
        i = bisect_right(self._sorted, code)
        return i < len(self._sorted) and self._sorted[i].startswith(code)

    def read(self, text: str | None) -> Reading:
        text = clean(text or "").rstrip()
        found = []
        for pattern in self._patterns:
            for m in pattern.finditer(text):
                raw, start = m.group(1), m.start(1)
                code = squeeze(raw)
                # "anh 1001" is not NH1001: a prefix cut out of a word counts only when written the way the shop writes it
                inside_word = start and text[start - 1].isalpha() and raw[0].isalpha()
                if code in self.codes and not (inside_word and raw != code and (code, raw) not in self._written):
                    found.append((start, m.end(1), code))
        found = [a for a in found if not any(b[0] <= a[0] and a[1] <= b[1] and a[:2] != b[:2] for b in found)]
        cut = {code for _, end, code in found if end == len(text) and self._longer(code)}
        orders = {self.codes[code] for _, _, code in found if code not in cut}
        hints = {self.codes[code] for code in cut}
        orders |= {self.marked[n] for n in re.findall(r"#(\d+)(?!\d|[A-Z](?![A-Z0-9])|[-/_]\d{1,2}(?!\d))", text) if n in self.marked}
        hints |= {self.numbers[m.group()] for m in _BARE.finditer(text) if m.group() in self.numbers
                  and not any(start <= m.start() < end for start, end, _ in found)}
        return Reading(frozenset(orders), frozenset(hints - orders))
