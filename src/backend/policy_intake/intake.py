"""Identify a PDF locally. Filing it against a contract does not verify its terms."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from hashlib import sha256
import re
import unicodedata

from backend.agents.pii import looks_personal
from backend.policy_catalog import ContractTerm
from backend.policy_catalog.documents import MIN_CONFIDENCE, _fold


# The catalogue also includes payment methods such as CASH and BANK_TRANSFER.
# These are not provider names. Keep aliases independent of this shop's contracts
# so a second provider outside its catalogue still prevents an automatic match.
_BRANDS = {
    'GHN': ('ghn', 'giao hang nhanh'), 'GHTK': ('ghtk', 'giao hang tiet kiem'),
    'JNT': ('jnt', 'j&t', 'j & t', 'j and t'), 'VIETTELPOST': ('viettel post', 'viettelpost'),
    'SHOPEE': ('shopee',), 'SHOPEEFOOD': ('shopeefood', 'shopee food'),
    'SHOPEEPAY': ('shopeepay', 'shopee pay'), 'TIKTOK': ('tiktok', 'tik tok'),
    'GRABFOOD': ('grabfood', 'grab food'), 'LAZADA': ('lazada',),
    'MOMO': ('momo', 'mo mo'), 'ZALOPAY': ('zalopay', 'zalo pay'),
    'VNPAY': ('vnpay', 'vn pay'), 'ONEPAY': ('onepay', 'one pay'), 'VIETQR': ('vietqr', 'viet qr'),
}
_NAMES = {name: code for code, names in _BRANDS.items() for name in names}
_PROVIDER = re.compile(r'\b(?:' + '|'.join(map(re.escape, sorted(_NAMES, key=len, reverse=True))) + r')\b')
_CODE = re.compile(r'\bCTR-[0-9]+\b(?![-/][\w]|\.\d)', re.I)
_MARKER = re.compile(r'\bCTR(?=\b|_|[0-9])', re.I)
_LINK = re.compile(r'(?:https?://|www\.)\S+|\S+@\S+', re.I)


def match_document(doc: dict, contracts: Iterable[ContractTerm] | Mapping[str, ContractTerm], *,
                   merchant_id: str) -> dict:
    """Use all pages of an already-read document and only the caller's eligible contract set."""
    terms = contracts.values() if isinstance(contracts, Mapping) else contracts
    local = [c for c in terms if c.merchant_id == merchant_id]
    pages = doc.get('pages', ())
    text = '\n'.join(p['text'] for p in pages)
    found = _CODE.findall(text)
    ids = {value.upper() for value in found}
    names = re.sub(r'[^a-z0-9&]+', ' ', _fold(_LINK.sub(' ', text)))
    providers = {_NAMES[name] for name in _PROVIDER.findall(names)}
    related = {c.contract_id for c in local if c.contract_id in ids or c.provider_code in providers}

    def unmatched(reason):
        return dict(contract_id=None, candidate_ids=sorted(related or {c.contract_id for c in local}),
                    match_basis='unmatched', reason=reason)

    if not local:
        return unmatched('Cửa hàng chưa có hợp đồng phù hợp.')
    if not pages or any(not p['text'].strip() or p.get('incomplete') or (
            p.get('method') == 'ocr' and (p.get('confidence') or 0) < MIN_CONFIDENCE) for p in pages):
        return unmatched('Có trang chưa đọc rõ. Cần đối chiếu bản gốc trước khi ghép hợp đồng.')
    if any(mid.upper() != merchant_id for mid in re.findall(r'\bMCH-\d+\b', text, re.I)):
        return unmatched('Mã cửa hàng trong tài liệu chưa khớp với cửa hàng đang mở.')
    if len(found) != len(_MARKER.findall(text)):
        return unmatched('Mã hợp đồng trong tài liệu chưa đọc được đầy đủ.')
    if len(ids) > 1:
        return unmatched('Tài liệu dẫn nhiều mã hợp đồng. Cần xác định hợp đồng chính.')
    if len(providers) > 1:
        return unmatched('Tài liệu nhắc đến nhiều đối tác. Cần xác định bên ký hợp đồng.')
    if ids:
        matches = [c for c in local if c.contract_id in ids]
        if len(matches) != 1:
            return unmatched('Mã trong tài liệu chưa khớp duy nhất với một hợp đồng tại cửa hàng.')
        if providers and matches[0].provider_code not in providers:
            return unmatched('Tên đối tác không khớp với mã hợp đồng trong tài liệu.')
        basis, reason = 'contract_id', 'Mã hợp đồng trong tài liệu khớp với hồ sơ của cửa hàng.'
    else:
        matches = [c for c in local if c.provider_code in providers]
        if not matches:
            return unmatched('Chưa tìm được mã hợp đồng hoặc đối tác phù hợp trong tài liệu.')
        if len(matches) > 1:
            return unmatched('Đối tác có nhiều hợp đồng tại cửa hàng. Cần chọn đúng hợp đồng.')
        basis, reason = 'provider', 'Tên đối tác khớp với một hợp đồng duy nhất tại cửa hàng.'
    key = matches[0].contract_id
    return dict(contract_id=key, candidate_ids=[key], match_basis=basis, reason=reason)


# Unknown filename words can be personal names. Keep only ordinary filing terms
# and partner names. Never use the filename to infer the provider or contract.
_TITLE_WORDS = set((
    'hop dong phu luc thoa thuan dieu khoan kien bang bieu phi gia dich vu van chuyen giao nhan hang '
    'doi soat thu ho chinh sach thanh toan thuong mai dien tu san nha cung cap doi tac kenh ban don '
    'hang quy trinh tra soat ho so chung tu du an ban goc chinh sua doi bo sung hieu luc ky ket '
    'thang quy nam ngay ban moi cu mau dinh kem tai lieu tong dai so scan hd hdong hdvc pl ctr cod '
    'logistics express shop contract agreement appendix service fee fees terms policy final signed copy'
).split()) | {word for name in _NAMES for word in name.split()}


def safe_title(filename, digest, day) -> str:
    """Return a short local display title, with a stable date/hash fallback for unsafe filenames."""
    raw = unicodedata.normalize('NFC', filename).strip() if isinstance(filename, str) else ''
    if raw.lower().endswith('.pdf'):
        stem = raw[:-4].strip()
        words = re.sub(r'[^a-z0-9&]+', ' ', _fold(stem)).strip()
        if (1 <= len(stem) <= 120 and re.fullmatch(r'[\w .()&+\-]+', stem) and '..' not in stem
                and words and not looks_personal(stem) and not looks_personal(words)
                and not re.search(r'\d(?:[ _.-]*\d){8}', stem)
                and all(word in _TITLE_WORDS or re.fullmatch(r'(?:v|q|t|pl)?\d{1,8}', word)
                        for word in words.split())):
            return ' '.join(stem.replace('_', ' ').split())
    if isinstance(day, datetime):
        day = day.date()
    if not isinstance(day, date):
        try:
            day = date.fromisoformat(day)
        except (TypeError, ValueError):
            day = date.today()
    if not isinstance(digest, str) or not re.fullmatch('[a-fA-F0-9]{64}', digest):
        digest = sha256(raw.encode('utf-8', errors='replace')).hexdigest()
    return f'Hợp đồng {day:%d-%m-%Y} · {digest[:8].lower()}'
