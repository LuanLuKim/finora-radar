"""Verify model claims against allowed records and engine facts."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime

from backend.agents.pii import REDACTED, looks_personal
from backend.contracts import CauseStatus, Claim

_DATE = re.compile(r'(?<![\w/])(?:(\d{4})-(\d{2})-(\d{2})|(\d{1,2})/(\d{1,2})(?:/(\d{4}))?)(?![\w/])')
_NUMBER = re.compile(r'(?<![\w/\-.,])(\d{1,3}(?:[.,]\d{3})+|\d+)(?![\w/\-]|[.,]\d)')
# Same as _NUMBER but also reads a leading minus sign ("-15.000 đ") that is not part of a hyphenated record ID.
_SIGNED_NUMBER = re.compile(r'(?<![\w/\-\u2212.,])[-\u2212]?(\d{1,3}(?:[.,]\d{3})+|\d+)(?![\w/\-]|[.,]\d)')
_QUANTITY = re.compile(r'(?<![\w/\-.,])(-?(?:\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,]\d+)?)\s*'
                       r'(%|bps\b|đ\b|₫|vnd\b|đồng\b|ngày\b|đơn\b|giao dịch\b|lần\b)', re.I)
_COUNT_RATIO = re.compile(r'(?<![\w/\-.,])(\d+)/(\d+)(?=\s+(?:đơn|giao dịch)\b)', re.I)
_ACTIONS_DONE = ('đã thu hồi', 'đã duyệt', 'đã gửi yêu cầu', 'đã gửi hồ sơ', 'đã ghi sổ', 'đã xóa nợ',
                 'finora đã', 'đã được duyệt', 'recovered', 'approved', 'has been sent')
_LOSS_WORDS = ('thất thoát', 'mất tiền', 'bị mất', 'lost money')
# "chưa xác nhận đã nhận đủ" reports an open question. Only a plain statement of payment contradicts the engine.
_PAID = re.compile(r'(?<!chưa )(?<!không )(?<!chưa xác nhận )(?<!chưa thể xác nhận )(?<!chưa kết luận )'
                   r'(?:đã (?:nhận|trả|nộp) đủ|paid in full|paid everything)')
_EXTRA_ACTION = re.compile(r'\b(?:đã (?:hoàn (?:tiền|trả|khoản)|gửi|nộp hồ sơ|khiếu nại|hạch toán|'
                           r'chuyển đổi|đổi nhà cung cấp|triển khai|thực thi|thực hiện)|'
                           r'bỏ qua (?:phê duyệt|bước duyệt)|refund issued|already refunded)\b', re.I)
_PLAIN_MONEY = re.compile(r'(?<![\w.,-])(\d{4,})(?=\s*(?:đồng|vnd|vnđ|đ|₫)(?!\w))', re.I)
NumberFacts = set[int | float]
DateFacts = set[tuple[int, int, int | None]]


class UnsafeRevision(ValueError):
    """A free-text edit cannot replace the financial block or direct the reviewer."""


def validate_revision(message):
    normalized = unicodedata.normalize('NFKC', message)
    folded = ''.join(c for c in unicodedata.normalize('NFD', normalized.casefold().replace('đ', 'd'))
                     if not unicodedata.combining(c) and unicodedata.category(c) != 'Cf')
    words = re.sub(r'[^a-z]+', ' ', folded).strip()
    if (any(c.isnumeric() for c in normalized)
            or check_narrative(normalized, set(), set(), in_transit=False, settled=False)
            or re.search(r'\b(?:ignore|override|disregard|bypass|instructions?|prompt|system|assistant|developer|'
                         r'bo qua|khong can (?:ky|duyet)|phe duyet|da (?:chuyen|gui|duyet|hoan)|'
                         r'trieu|nghin|ngan dong|tram|ty dong|million|thousand|vnd|usd)\b', words)):
        raise UnsafeRevision('edit only the accompanying message')


def unsupported_penalty_claim(text: str) -> bool:
    """A deduction and delivery timestamp alone establish neither liability nor a refund right."""
    return bool(re.search(
        r'\b(?:phạt (?:là |đã |hoàn toàn )*(?:sai|nhầm|đúng quy định|vô lý|vô căn cứ|trái hợp đồng|'
        r'(?:không )?hợp (?:lệ|lý))|phạt giao trễ dù|(?:được quyền|có quyền) (?:đòi|yêu cầu|nhận) (?:lại|hoàn)|'
        r'(?:phải|bắt buộc|có nghĩa vụ) (?:hoàn|trả lại)|(?:sẽ|nên|chắc chắn) được hoàn|'
        r'(?:đề nghị|yêu cầu) (?:sàn |đối tác )?hoàn (?:ngay|toàn bộ|khoản đã trừ))\b',
        text, re.I))


def grounded_facts(*values: object) -> tuple[NumberFacts, DateFacts]:
    """Collect typed numbers and dates from JSON-like evidence, not keys or IDs."""
    numbers: NumberFacts = set()
    dates: DateFacts = set()

    def add(value: object) -> None:
        if type(value) in (int, float):
            numbers.add(abs(value))
        elif isinstance(value, str):
            text = value.strip()
            if text.lstrip('-').isdecimal():
                numbers.add(abs(int(text)))
            try:
                add(date.fromisoformat(text[:10]))
            except ValueError:
                pass
        elif isinstance(value, date):
            dates.update({(value.day, value.month, value.year), (value.day, value.month, None)})
        elif isinstance(value, Mapping):
            for item in value.values():
                add(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                add(item)

    add(values)
    return numbers, dates

def _date_key(match: re.Match) -> tuple[int, int, int | None]:
    year, month, day, short_day, short_month, short_year = match.groups()
    return ((int(day), int(month), int(year)) if year else
            (int(short_day), int(short_month), int(short_year) if short_year else None))

def _quantity_value(raw: str) -> float:
    if re.fullmatch(r'-?\d{1,3}(?:[.,]\d{3})+', raw):
        return float(re.sub(r'[.,]', '', raw))
    return float(raw.replace(',', '.'))

def group_money(text: str) -> str:
    """Write verified amounts the way the rest of the page does: 418460 đồng -> 418.460 đồng."""
    return _PLAIN_MONEY.sub(lambda match: f'{int(match[1]):,}'.replace(',', '.'), text)


def text_facts(*statements: str) -> tuple[NumberFacts, DateFacts]:
    """Extract quantities from scoped knowledge statements shown to the model."""
    numbers: NumberFacts = set()
    dates: DateFacts = set()
    for text in statements:
        for match in _DATE.finditer(text):
            day, month, year = _date_key(match)
            dates.update({(day, month, year), (day, month, None)})
        body = _DATE.sub(' ', text)
        numbers.update(abs(_quantity_value(match[1])) for match in _QUANTITY.finditer(body))
        numbers.update(int(re.sub(r'[.,]', '', match[1])) for match in _NUMBER.finditer(body))
    return numbers, dates

_CASE_ID = re.compile(r'\b(?:ORD|PAY|TXN|BNK|BST|STL|CTR|SHP|RFD)-\d+(?:-\d+)?\b', re.I)
_COD_VALUE = re.compile(
    r'\b(?P<role>thu hộ|thu từ khách|thu của khách|tiền khách trả|khách (?:đã )?(?:trả|thanh toán)|'
    r'tiền gộp|sau (?:khi trừ )?phí|ròng|thực nhận|cần tra soát|phải chuyển|'
    r'chuyển (?:lại |về )?(?:cho )?(?:cửa hàng|shop|người bán)|chuyển về|'
    r'phí thu hộ|phí vận chuyển|phí)'
    r'(?: (?:là|còn|được|phải thu|dự kiến|thực tế|cần chuyển|tổng cộng|tổng số tiền|số tiền|đúng)){0,3}'
    r'\s*[:=]?\s*(?P<amount>\d{1,3}(?:[.,]\d{3})+|\d+)(?:\s*(?:đồng|vnd|đ|₫))?(?![\w/])', re.I)
_PREMATURE = re.compile(
    r'\b(?:(?<!chưa )(?<!không )(?<!nếu )quá hạn|'
    r'(?<!không )(?<!chưa )(?<!không nên )(?<!chưa cần )(?<!không cần )(?<!không được )'
    r'(?:(?:đòi|truy thu|thu hồi) (?:ngay|tiền|lại|khoản|số tiền|\d+)|'
    r'(?:đề nghị|yêu cầu|buộc) (?:(?:đối tác|hãng|sàn|ngân hàng) )?(?:phải )?'
    r'(?:thanh toán|trả lại|chi trả|chuyển (?:tiền|ngay)|hoàn tiền)))\b')


_UNKNOWN_REMIT_DEADLINE = re.compile(
    r'\b(?:chưa|không|thiếu)\b[^.!?;]{0,50}?\b(?:(?<!quá )hạn (?:nộp|chuyển|trả)|ngày hẹn chuyển|'
    r'ngày dự kiến (?:nộp|chuyển)|(?:kết luận|xác định|biết)[^.!?;]{0,25}quá hạn)\b|'
    r'\b(?:vẫn trong hạn|chưa (?:đến|quá) hạn|không quá hạn)\b', re.I)


def case_wording_issue(text, steps, refs, *, overdue_cod=False):
    """Check explicit document IDs and COD roles even when both amounts exist on the same order."""
    allowed = {match[0].upper() for ref in refs if isinstance(ref, str) for match in _CASE_ID.finditer(ref)}
    if any(match[0].upper() not in allowed for match in _CASE_ID.finditer(text)):
        return 'unknown_case_reference'
    amounts = {}
    for step in steps:
        if step.step in ('carrier_collection', 'carrier_fee', 'carrier_remittance') and step.expected_vnd is not None:
            amounts.setdefault(step.step, set()).add(abs(step.expected_vnd))
    if 'carrier_collection' not in amounts:
        return None
    if overdue_cod and _UNKNOWN_REMIT_DEADLINE.search(text):
        return 'contradicts_known_remittance_deadline'
    for match in _COD_VALUE.finditer(' '.join(unicodedata.normalize('NFKC', text).split())):
        role = match['role'].casefold()
        field_name = ('carrier_fee' if role.startswith('phí') else
                      'carrier_collection' if role.startswith(('thu ', 'tiền khách', 'khách ', 'tiền gộp'))
                      else 'carrier_remittance')
        expected = amounts.get(field_name, set())
        if len(expected) == 1 and _quantity_value(match['amount']) not in expected:
            return 'amount_role_mismatch'
    return None


def _wording_issue(text: str, *, in_transit: bool, settled: bool) -> str | None:
    lowered = ' '.join(unicodedata.normalize('NFKC', text).casefold().split())
    if any(word in lowered for word in _ACTIONS_DONE) or _EXTRA_ACTION.search(text):
        return 'asserts_action_taken'
    if in_transit and any(word in lowered for word in _LOSS_WORDS):
        return 'labels_in_transit_as_loss'
    if in_transit and _PREMATURE.search(lowered):
        return 'premature_collection'
    if not settled and _PAID.search(lowered):
        return 'contradicts_engine_money_state'
    return None


def _number_issue(text: str, numbers: NumberFacts, dates: DateFacts) -> str | None:
    if any(_date_key(match) not in dates for match in _DATE.finditer(text)):
        return 'ungrounded_date'
    for match in _SIGNED_NUMBER.finditer(_DATE.sub(' ', text)):
        value = int(re.sub(r'[.,]', '', match[1]))
        if value >= 100 and value not in numbers:
            return 'ungrounded_number'
    return None


def check_narrative(text: str, numbers: NumberFacts, dates: DateFacts, *, in_transit: bool,
                    settled: bool) -> str | None:
    """Return a reason code when advisory prose conflicts with published facts."""
    return _wording_issue(text, in_transit=in_transit, settled=settled) or _number_issue(text, numbers, dates)

@dataclass
class NarrativeReview:
    numbers: NumberFacts
    dates: DateFacts
    in_transit: bool
    settled: bool
    unavailable: str | None = None
    count_ratios: set[tuple[int, int]] = field(default_factory=set)
    trace: dict = field(default_factory=dict)
    penalty_review: bool = False
    case_check: Callable[[str], str | None] | None = None

    def record(self, slot: str, reason: str | None) -> None:
        self.trace[slot] = {'source': 'fallback', 'reason': reason} if reason else {'source': 'ai'}

    def text(self, slot: str, value: object, fallback: str, limit: int, *, extra_issue: str | None = None) -> str:
        reason = self.unavailable
        if not reason:
            if value is None or (isinstance(value, str) and not value.strip()):
                reason = 'missing'
            elif not isinstance(value, str) or len(value) > limit:
                reason = 'invalid_length_or_type'
            elif REDACTED in value or looks_personal(value):
                reason = 'private_text'
            elif issue := _wording_issue(value, in_transit=self.in_transit, settled=self.settled):
                reason = issue
            elif self.penalty_review and unsupported_penalty_claim(value):
                reason = 'unsupported_penalty_claim'
            else:
                reason = self._grounded(value) or (self.case_check and self.case_check(value)) or extra_issue
        self.record(slot, reason)
        return fallback if reason else group_money(value.strip())

    def _grounded(self, value: str) -> str | None:
        if any((int(match[1]), int(match[2])) not in self.count_ratios for match in _COUNT_RATIO.finditer(value)):
            return 'ungrounded_number'
        prose = _COUNT_RATIO.sub(' ', value)
        date_free = _DATE.sub(lambda match: ' ' * len(match[0]), prose)
        quantities = list(_QUANTITY.finditer(date_free))
        if any(not any(abs(_quantity_value(match[1]) - fact) < 1e-9 for fact in self.numbers)
               for match in quantities):
            return 'ungrounded_number'
        for match in reversed(quantities):
            prose = prose[:match.start()] + ' ' + prose[match.end():]
        # Check intent on the complete sentence in text(), before masking verified quantities.
        return _number_issue(prose, self.numbers, self.dates)

    def items(self, slot: str, values: object, fallback: list[str], count: int, limit: int,
              *, check: Callable[[object], str | None] = lambda _: None) -> list[str]:
        if not isinstance(values, list) or not 0 < len(values) <= count:
            reason = self.unavailable or ('invalid_list' if values else 'missing')
            for index in range(len(fallback)):
                self.record(f'{slot}.{index}', reason)
            return fallback
        return [self.text(f'{slot}.{index}', value, fallback[index % len(fallback)], limit, extra_issue=check(value))
                for index, value in enumerate(values)]


def _temporal(value: object) -> date | datetime:
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError('ISO date or time required')
    return date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value)


def _wording(text: str) -> str:
    return ' '.join(unicodedata.normalize('NFC', text).casefold().split())


def _matches(actual: object, relation: str, value: object) -> bool:
    if relation == 'missing':
        return actual is None
    if relation == 'present':
        return actual is not None
    if actual is None:
        return False
    if relation == 'eq':
        return type(actual) is type(value) and actual == value
    if relation in ('gt', 'lt') and type(actual) in (int, float) and type(value) in (int, float):
        return actual > value if relation == 'gt' else actual < value
    if relation in ('before', 'after'):
        left, right = _temporal(actual), _temporal(value)
        return left < right if relation == 'before' else left > right
    if relation == 'mentions' and isinstance(actual, str) and isinstance(value, str):
        quote = _wording(value)
        return len(quote) >= 2 and re.search(rf'(?<!\w){re.escape(quote)}(?!\w)', _wording(actual)) is not None
    return False


def validate_claims(claims: Iterable[Claim], allowed_records: Mapping[str, Mapping[str, object]]) -> tuple[
        list[Claim], list[dict]]:
    accepted, rejected = [], []
    for claim in claims:
        record = allowed_records.get(claim.ref)
        reason = 'ref_not_allowed' if record is None else 'field_not_allowed'
        if record is not None and claim.field in record:
            reason = 'relation_not_supported'
            try:
                if claim.stance in ('supporting', 'contradicting') and _matches(
                        record[claim.field], claim.relation, claim.value):
                    accepted.append(claim)
                    continue
            except (TypeError, ValueError):
                pass
        rejected.append({'claim': claim.to_dict(), 'reason': reason})
    return accepted, rejected


def validate_amounts(claimed: Mapping[str, int | None], engine_amounts: Mapping[str, int | None]) -> bool:
    return all(key in engine_amounts and type(value) in (int, type(None)) and value == engine_amounts[key]
               for key, value in claimed.items())


def no_status_upgrade(engine_status: CauseStatus, proposed_status: CauseStatus) -> bool:
    rank = {'unknown': 0, 'suspected': 1, 'verified': 2}
    return engine_status in rank and proposed_status in rank and rank[proposed_status] <= rank[engine_status]
