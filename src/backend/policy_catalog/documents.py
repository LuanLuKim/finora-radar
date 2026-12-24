"""Bounded, local extraction. Each candidate is a single source passage, never a new policy."""
from __future__ import annotations

import base64
from datetime import date
from decimal import Decimal
from hashlib import sha256
import re
import unicodedata

from backend.data_integration.workbooks import MAX_FILE_BYTES, read_sheets
from .pdf_reader import MAX_CHARS, MIN_CONFIDENCE, read_pdf


_DATE = r'(\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4})'
_CLAUSE = re.compile(r'\b(?:điều|khoản|article|clause|section)\s+\d+(?:\.\d+)*[a-z]?\b', re.I)
_EVENTS = {
    'settlement_date': r'lap bang ke|(?:ngay |sau |tu )bang ke|ngay doi soat|settlement.date',
    'delivered_at': r'giao (?:hang )?(?:cho )?khach|giao hang thanh cong|delivered.at|delivery.date',
    'expected_payout_date': r'du kien chuyen tien|expected.payout.date',
    'due_with_grace': r'het an han|due.with.grace',
}
_VALUES = {'mot': 1, 'hai': 2, 'ba': 3, 'nam': 5, 'bay': 7, 'muoi': 10}
_DURATION = re.compile(r'\b(\d{1,4}|mot|hai|ba|nam|bay|muoi)\s+(ngay(?: lam viec| theo lich)?|'
                       r'(?:business |calendar )?days?)\b')


def _fold(value):
    text = unicodedata.normalize('NFD', value.casefold().replace('đ', 'd'))
    return ''.join(c for c in text if not unicodedata.combining(c)).replace('_', ' ')


def _date(text, pattern):
    match = re.search(r'(?:' + pattern + r')\s*[:\-]?\s*(?:ngay\s*)?' + _DATE, text)
    if match:
        value = match[1]
        try:
            if re.match(r'\d{4}-', value):
                return date.fromisoformat(value).isoformat()
            day, month, year = re.split(r'[/.-]', value)
            return date(int(year), int(month), int(day)).isoformat()
        except ValueError:
            pass
    return None


def _label(text, pattern):
    match = re.search(r'(?:^|[.|\n;]\s*)(?:' + pattern + r')\s*:\s*([^|.\n]{1,160})(?=[|.\n]|$)', text, re.I)
    return match[1].strip() if match else ''


_AMOUNT = r'(\d{1,3}(?:[., ]\d{3})+|\d{1,8})(?![\d]|[.,]\d|\s*%)\s*(trieu|nghin|ngan|dong|vnd|d|₫)?'
_REGION = r'noi tinh|lien tinh|noi vung|lien vung|noi thanh|ngoai thanh|noi mien|lien mien|mien (?:bac|trung|nam)|vung [a-z0-9]+'


def _dong(number, unit):
    return int(re.sub(r'\D', '', number)) * {'trieu': 1000000, 'nghin': 1000, 'ngan': 1000}.get(unit, 1)


def _finance(excerpt, warnings):
    """Read-only facts from the quoted passage, never inputs to deadline or fee calculations."""
    text = _fold(excerpt)
    facts = {}
    rates = {int(Decimal(rate.replace(',', '.')) * 100) for rate in re.findall(
        r'\b(?:phi (?:thu ho(?: \(?cod\)?)?|cod)|cod fee)\s*(?:la|bang|:|=)?\s*(\d{1,2}(?:[,.]\d{1,2}0*)?)\s*%', text)}
    if len(rates) == 1:
        facts['cod_fee_bps'] = rates.pop()
    elif rates:
        warnings.append('Có nhiều mức phí COD trong một đoạn. Kiểm tra điều kiện của từng mức.')
    if re.search(r'\bcod\b|thu ho', text):
        waiver = re.search(r'\bmien (?:phi|thu phi)[^.;|]{0,60}?(>=|≥|>|tu|tren|lon hon hoac bang|lon hon|vuot|it nhat)'
                           r'\s*' + _AMOUNT, text)
        if waiver:
            facts['waiver_vnd'] = _dong(waiver[2], waiver[3])
            facts['waiver_operator'] = 'gt' if waiver[1] in ('>', 'tren', 'lon hon', 'vuot') else 'gte'
    payout = re.search(r'\bt\s*\+\s*(\d{1,3})\b\s*(?:\(?\s*(ngay lam viec|business days?|ngay theo lich|calendar days?))?', text)
    if payout:
        unit = payout[2] or ''
        facts.update(payout_days=int(payout[1]), payout_day_type=(
            'business' if 'lam viec' in unit or 'business' in unit else 'calendar' if unit else 'unknown'))
    returns = re.search(r'\b(?:phi (?:chuyen )?hoan|phi tra hang|return fee)\b', text)
    if returns:
        fees = {}
        fixed = re.match(r'\s*(?:hang )?(?:moi luot )?(?:la|:|=)?\s*' + _AMOUNT, text[returns.end():])
        if fixed and fixed[2]:
            facts['return_flat_vnd'] = _dong(fixed[1], fixed[2])
        for match in re.finditer(r'\b(' + _REGION + r')\b\s*(?:la|:|=|-)?\s*' + _AMOUNT, text[returns.end():]):
            start, end = match.span(1)
            region = excerpt[returns.end() + start:returns.end() + end].lower()
            fees[region] = _dong(match[2], match[3])
        if fees:
            facts['return_fee_vnd'] = fees
        elif re.search(r'theo (?:khu )?vung|theo mien|theo khu vuc', text):
            facts['return_fee_by_region'] = True
            warnings.append('Phí hoàn phụ thuộc khu vực. Cần đối chiếu bảng giá theo vùng.')
    return facts


def _terms(excerpt):
    text = _fold(excerpt)
    fields = {}
    warnings = []
    for name, prefix in (
        ('effective_from', r'hieu luc(?: ke)? tu|ap dung(?: ke)? tu|effective from|hoi to tu|co hieu luc ngay'),
        ('effective_to', r'den het|het hieu luc|den|effective to|through'),
        ('signed_on', r'ngay ky|ky ngay|signed on'),
    ):
        if value := _date(text, prefix):
            fields[name] = value
    contact = _label(excerpt, 'đầu mối(?: tiếp nhận| đối soát)?|liên hệ|contact')
    evidence = _label(excerpt, r'(?:chứng từ(?: cần có)?|hồ sơ(?: tra soát)?)(?: (?:bao )?gồm)?|evidence')
    if not evidence:
        prose = re.search(r'(?:^|[.|\n;]\s*)(?:chứng từ(?: cần có)?|hồ sơ(?: tra soát)?)'
                          r'\s+(?:bao )?gồm\s+([^|.\n]{1,160})(?=[|.\n]|$)', excerpt, re.I)
        evidence = prose[1].strip() if prose else ''
    if contact:
        fields['contact'] = contact
    if evidence:
        fields['evidence'] = [part.strip() for part in re.split('[;,]', evidence) if part.strip()]
    # Recognize dates only from a deadline clause or explicit spreadsheet columns.
    duration = [m for m in _DURATION.finditer(text) if not re.search(r'\bt\s*\+\s*$', text[:m.start()])]
    count = re.search(r'(?:so ngay|deadline days)\s*:\s*(\d{1,4})\b', text)
    if count or duration and re.search(r'khieu nai|phan hoi|tra soat|thoi han|deadline|appeal', text):
        tail = text[duration[0].end():].split('.', 1)[0] if duration and not count else text
        events = [k for k, pattern in _EVENTS.items() if re.search(pattern, tail)]
        if len(events) == 1 and len(duration) <= 1:
            number = count[1] if count else duration[0][1]
            fields.update(deadline_event=events[0], deadline_days=int(number) if number.isdigit() else _VALUES[number])
            unit = text if count else duration[0][2]
            if 'lam viec' in unit or 'business' in unit:
                fields['day_type'] = 'business'
            elif 'lich' in unit or 'calendar' in unit:
                fields['day_type'] = 'calendar'
            else:
                warnings.append('Cần xác nhận cách đếm ngày theo hợp đồng.')
        else:
            warnings.append('Chưa tách được một mốc bắt đầu và thời hạn duy nhất.')
    if 'phat' in text or 'penalty' in text:
        basis = [key for key, pattern in (('handover', r'ban giao|handover'),
                 ('delivery', r'giao (?:hang )?(?:cho )?khach|delivery')) if re.search(pattern, text)]
        if len(basis) == 1 and not re.search(r'khong (?:dung|tinh|ap dung|can cu)', text):
            fields['penalty_basis'] = basis[0]
        else:
            warnings.append('Kiểm tra mốc tính phạt và các ngoại lệ.')
    if 'effective_from' not in fields:
        warnings.append('Bổ sung ngày hiệu lực từ tài liệu gốc.')
    if 'hoi to' in text or 'retroactive' in text or (
            fields.get('signed_on', '') > fields.get('effective_from', '9999-12-31')):
        warnings.append('Có dấu hiệu hồi tố. Kiểm tra ngày ký và căn cứ cho phép áp dụng trở về trước.')
    return fields, warnings


def _passages(text, location):
    # Keep the exact page/line boundary and original wording. Never silently
    # shorten a clause that might contain an exception.
    matches = list(re.finditer(r'(?im)^[ \t]*(?:điều|article|section|clause)\s+\d+', text))
    starts = sorted({0, *(m.start() for m in matches), len(text)})
    for start, end in zip(starts, starts[1:]):
        part = text[start:end].strip()
        if not part:
            continue
        ref = location or f"Dòng {text.count(chr(10), 0, start) + 1}"
        if match := _CLAUSE.search(part):
            ref += ' · ' + match[0]
        yield ref, part


def _normalize(text):
    return ' '.join(unicodedata.normalize('NFC', text).split())


def verify_quote(document, page, quote):
    """Match a single page. Only Unicode composition and whitespace may differ."""
    if type(page) is not int or page < 1 or not isinstance(quote, str):
        return False
    expected = _normalize(quote)
    if not expected or len(expected) > MAX_CHARS:
        return False
    text = next((p['text'] for p in document['pages'] if p['page'] == page), '')
    # A partial number such as "7 ngày" inside "17 ngày" is not valid evidence.
    left = r'(?<!\w)' if expected[0].isalnum() else ''
    right = r'(?!\w)' if expected[-1].isalnum() else ''
    if expected[0].isdecimal():
        left += r'(?<!\d[.,])'
    if expected[-1].isdecimal():
        right += r'(?![.,]\d)'
    return bool(re.search(left + re.escape(expected) + right, _normalize(text)))


def _decode(body):
    if not isinstance(body, dict):
        raise ValueError('invalid format')
    kind = body.get('format')
    source = body.get('source_kind')
    content = body.get('content')
    if (kind not in ('pdf', 'xlsx', 'text') or source not in ('private_contract', 'public_policy')
            or not isinstance(content, str) or len(content) > 2_800_000):
        raise ValueError('invalid format')
    try:
        raw = content.encode() if kind == 'text' else base64.b64decode(content, validate=True)
    except ValueError:
        raise ValueError('invalid content') from None
    if not 0 < len(raw) <= MAX_FILE_BYTES:
        raise ValueError('invalid file size')
    return kind, source, raw


def _read_contract(body):
    kind, source, raw = _decode(body)
    pages, warnings, sheet_rows = [], [], {}
    if kind == 'pdf':
        pages, warnings = read_pdf(raw)
    elif kind == 'xlsx':
        total = 0
        for number, (sheet, rows) in enumerate(read_sheets(raw, preserve_percent=True).items(), 1):
            first = next(i for i, row in enumerate(rows) if any(row))
            header = rows[first]
            parts = []
            # Keep original line numbers in the worksheet page. Header labels travel
            # with their values and do not form a second, independent clause.
            lines = [''] * len(rows)
            total += len(rows) - 1
            if total > MAX_CHARS:
                raise ValueError('document too large')
            for i, row in enumerate(rows[first + 1:], first + 2):
                if not any(row):
                    continue
                part = ' | '.join(f'{header[j]}: {v}' if j < len(header) and header[j] else v
                                  for j, v in enumerate(row) if v)
                part = ' '.join(part.splitlines())
                total += len(part)
                if total > MAX_CHARS:
                    raise ValueError('document too large')
                lines[i - 1] = part
                parts.append((f'{sheet} · dòng {i}', part))
            sheet_rows[number] = parts
            pages.append(dict(page=number, text='\n'.join(lines), method='native', confidence=None))
    else:
        text = raw.decode('utf-8-sig')
        if len(text) > MAX_CHARS:
            raise ValueError('document too large')
        pages.append(dict(page=1, text=text, method='native', confidence=None))
    return dict(format=kind, source_kind=source, sha256=sha256(raw).hexdigest(),
                pages=pages, warnings=warnings), sheet_rows


def read_contract(body):
    """Local source only. Never serialize the unfiltered page text in a public preview."""
    return _read_contract(body)[0]


def extract(body):
    """Return bounded candidates only, with page citations and extraction quality."""
    document, sheet_rows = _read_contract(body)
    candidates, skipped = [], 0
    for page in document.pop('pages'):
        number, method, score = page['page'], page['method'], page['confidence']
        if method == 'ocr' and (score is None or score < MIN_CONFIDENCE or not page['text'].strip()):
            skipped += 1
            continue
        location = f'Trang {number}' if document['format'] == 'pdf' else ''
        parts = sheet_rows.get(number, _passages(page['text'], location))
        for location, part in parts:
            excerpt = _normalize(part)
            if len(excerpt) > 1600 or len(candidates) >= 40:
                skipped += 1
                continue
            fields, warnings = _terms(excerpt)
            if method == 'ocr':
                warnings.append(f'Trang {number} dùng OCR. Cần đối chiếu trích đoạn với ảnh gốc.')
            financial_terms = _finance(excerpt, warnings)
            ids = sorted(set(re.findall(r'\bCTR-\d+\b', excerpt.upper())))
            if not fields and not financial_terms and not re.search(r'khiếu nại|tra soát|phạt|phí|hạn|phản hồi|penalty|deadline', excerpt, re.I):
                skipped += 1
                continue
            candidates.append(dict(reference=location, excerpt=excerpt, fields=fields, warnings=warnings,
                                   financial_terms=financial_terms, contract_ids=ids,
                                   page=number, method=method, confidence=score))
    return dict(document, skipped=skipped, candidates=candidates)
