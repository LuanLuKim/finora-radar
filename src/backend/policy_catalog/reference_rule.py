"""Bounded rules that normalise a partner's reference code. No regular expression, no expression evaluation.

``RuleDraft`` is the business condition a person confirmed from a notice. ``CandidateRule`` is what an engineer wants to
try. They are separate types on purpose: editing a candidate can never edit the condition it is checked against.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime

KIND = 'strip_prefix_once'
MAX_PREFIX = 16
MAX_STRIPS = 3


def _text(value, name: str, limit: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{name} is required')
    return value.strip()


def _day(value, name: str, *, optional: bool = False) -> date | None:
    if optional and value in (None, ''):
        return None
    if isinstance(value, datetime):
        raise ValueError(f'{name} must be a business date')
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f'{name} must be YYYY-MM-DD') from None


def _prefix(value) -> str:
    value = _text(value, 'prefix', MAX_PREFIX)
    if any(ch.isspace() for ch in value):
        raise ValueError('prefix cannot contain spaces')
    return value


@dataclass(frozen=True)
class RuleDraft:
    kind: str
    partner_id: str
    rail: str
    prefix: str
    effective_from: date
    effective_to: date | None
    recorded_at: datetime
    source_ref: str
    excerpt: str
    version: str

    def applies_to(self, partner_id: str | None, rail: str | None, day: date | None) -> bool | None:
        """None means the row lacks the date or the scope that would decide it."""
        if partner_id is None or rail is None or day is None:
            return None
        return (partner_id == self.partner_id and rail == self.rail and self.effective_from <= day
                and (self.effective_to is None or day <= self.effective_to))

    def normalize(self, code: str, partner_id: str | None, rail: str | None, day: date | None) -> str:
        if self.applies_to(partner_id, rail, day) and code.startswith(self.prefix) and len(code) > len(self.prefix):
            return code[len(self.prefix):]
        return code

    def known_on(self, moment: datetime) -> bool:
        return self.recorded_at <= moment

    def as_dict(self) -> dict:
        return {**asdict(self), 'effective_from': self.effective_from.isoformat(),
                'effective_to': self.effective_to.isoformat() if self.effective_to else None,
                'recorded_at': self.recorded_at.isoformat()}


@dataclass(frozen=True)
class CandidateRule:
    """A possibly wrong rule. ``None`` in a scope field means the engineer left that condition out."""
    prefix: str
    partner_id: str | None
    rail: str | None
    effective_from: date | None
    effective_to: date | None
    strips: int = 1
    on_ambiguous: str = 'hold'          # hold | first

    def applies_to(self, partner_id: str | None, rail: str | None, day: date | None) -> bool | None:
        for wanted, value in ((self.partner_id, partner_id), (self.rail, rail)):
            if wanted is not None and value is None:
                return None
            if wanted is not None and wanted != value:
                return False
        if day is None:
            return None if self.effective_from or self.effective_to else True
        return ((self.effective_from is None or self.effective_from <= day)
                and (self.effective_to is None or day <= self.effective_to))

    def normalize(self, code: str, partner_id: str | None, rail: str | None, day: date | None) -> str:
        if self.applies_to(partner_id, rail, day):
            for _ in range(self.strips):
                if not code.startswith(self.prefix) or len(code) == len(self.prefix):
                    break
                code = code[len(self.prefix):]
        return code

    def as_dict(self) -> dict:
        return {**asdict(self), 'effective_from': self.effective_from.isoformat() if self.effective_from else None,
                'effective_to': self.effective_to.isoformat() if self.effective_to else None}


_DRAFT = {'kind', 'partner_id', 'rail', 'prefix', 'effective_from', 'effective_to', 'recorded_at', 'source_ref',
          'excerpt', 'version'}
_CANDIDATE = {'prefix', 'partner_id', 'rail', 'effective_from', 'effective_to', 'strips', 'on_ambiguous'}


def validate(fields: dict) -> RuleDraft:
    if not isinstance(fields, dict) or set(fields) - _DRAFT:
        raise ValueError('unexpected rule fields')
    if fields.get('kind') != KIND:
        raise ValueError('unsupported rule kind')
    recorded = fields.get('recorded_at')
    if isinstance(recorded, str):
        try:
            recorded = datetime.fromisoformat(recorded)
        except ValueError:
            raise ValueError('recorded_at must be an ISO instant') from None
    if not isinstance(recorded, datetime) or recorded.utcoffset() is None:
        raise ValueError('recorded_at needs an offset')
    start = _day(fields.get('effective_from'), 'effective_from')
    end = _day(fields.get('effective_to'), 'effective_to', optional=True)
    if end and end < start:
        raise ValueError('effective_to is before effective_from')
    return RuleDraft(KIND, _text(fields.get('partner_id'), 'partner_id', 40), _text(fields.get('rail'), 'rail', 40),
                     _prefix(fields.get('prefix')), start, end, recorded, _text(fields.get('source_ref'), 'source_ref'),
                     _text(fields.get('excerpt'), 'excerpt', 1000), _text(fields.get('version'), 'version', 60))


def validate_candidate(fields: dict) -> CandidateRule:
    if not isinstance(fields, dict) or set(fields) - _CANDIDATE:
        raise ValueError('unexpected candidate fields')
    scope = {name: None if fields.get(name) in (None, '') else _text(fields[name], name, 40) for name in ('partner_id', 'rail')}
    strips = fields.get('strips', 1)
    if type(strips) is not int or not 1 <= strips <= MAX_STRIPS:
        raise ValueError('strips must be a small positive integer')
    if fields.get('on_ambiguous', 'hold') not in ('hold', 'first'):
        raise ValueError('unsupported ambiguity handling')
    start = _day(fields.get('effective_from'), 'effective_from', optional=True)
    end = _day(fields.get('effective_to'), 'effective_to', optional=True)
    if start and end and end < start:
        raise ValueError('effective_to is before effective_from')
    return CandidateRule(_prefix(fields.get('prefix')), scope['partner_id'], scope['rail'], start, end, strips,
                         fields.get('on_ambiguous', 'hold'))


def exact_candidate(rule: RuleDraft) -> CandidateRule:
    return CandidateRule(rule.prefix, rule.partner_id, rule.rail, rule.effective_from, rule.effective_to)
