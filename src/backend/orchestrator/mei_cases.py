"""The file of one complaint: who said what, which tables and receipts were attached, and when each became known.

Nothing is overwritten. A new version of a table replaces the old one only for runs that look at a later moment.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from backend.common.canonical import digest
from backend.data_integration import complaint_sources as tables
from backend.investigation import complaint_words, mei, mei_agent

from .assurance import ZONE, _commit, _guard, _repeat, _version

CASE, TABLE, RECEIPT, CONFIRMED = 'mei_case', 'mei_source', 'mei_receipt', 'mei_receipt_confirmed'
WORDS, WORDS_OK = 'mei_statement', 'mei_statement_confirmed'
LETTER = 'mei_letter'
FOLDER = Path(__file__).resolve().parents[3] / 'datasets/vnpt'
VN = timezone(timedelta(hours=7))
RECEIPT_COST = 1                       # simulated units, reported apart from the sources


def now() -> str:
    return datetime.now(VN).isoformat()


@lru_cache(maxsize=2)
def load(name: str) -> tuple[dict, ...]:
    return tuple(json.loads((FOLDER / name).read_text(encoding='utf-8')))


def _text(value, limit: int, name: str, least: int = 1) -> str:
    value = value.strip() if isinstance(value, str) else ''
    if not least <= len(value) <= limit or any(ord(c) < 32 for c in value):
        raise ValueError(f'{name}: cần từ {least} đến {limit} ký tự.')
    return value


# ------------------------------------------------------------------------------------------------ reading
def stored(store, mid: str, kind: str, case_id: str | None = None) -> list[dict]:
    rows = [r['payload'] for r in store.list(ZONE, kind, mid)]
    return sorted((r for r in rows if case_id in (None, r['case_id'])), key=lambda r: (r['case_id'], r['at']))


def all_cases(store, mid: str) -> dict[str, dict]:
    found = {c['complaint']['case_id']: c for c in load('mei-demo.json') if c['complaint']['merchant_id'] == mid}
    return found | {r['case_id']: dict(complaint=r['complaint'], rows=[]) for r in stored(store, mid, CASE)}


def case_of(store, mid: str, case_id: str) -> dict:
    found = all_cases(store, mid).get(case_id)
    if found is None:
        raise KeyError('unknown complaint')
    return found


def latest(store, mid: str, case: Mapping, later: bool = False) -> str:
    """The newest moment this case knows something about."""
    complaint = case['complaint']
    known = [r['at'] for kind in (TABLE, CONFIRMED) for r in stored(store, mid, kind, complaint['case_id'])]
    return max([complaint['later' if later else 'as_of'], *known])


def assemble(store, mid: str, case: Mapping, as_of: str) -> dict:
    """The complaint and its records as they stood at ``as_of``."""
    raw, cid = case['complaint'], case['complaint']['case_id']
    newest = {t['source']: t for t in stored(store, mid, TABLE, cid) if t['at'] <= as_of}
    rows = [r for r in case['rows'] if not (r['kind'] in {mei.SOURCES[s].kind for s in newest}
                                            or r['kind'] == 'mei_state' and r['fields']['source'].split(':')[0] in newest)]
    for source, t in newest.items():
        def add(kind, key, fields):
            rows.append(dict(kind=kind, key=f'{cid}/{key}', source_id=f"tệp {t['digest'][:12]}#{key}", available_at=t['at'], replaced_by=None,
                             merchant_id=mid, fields=fields))
        name = f"{source}-v{t['version_no']}"
        add('mei_state', f'STATE-{name}-', dict(source=f"{source}:{raw['partner_id']}", case=cid, period=t['period'], synced_to=t['synced_to']))
        for number, fields in enumerate(t['rows'], 1):
            add(mei.SOURCES[source].kind, f'{name}-{number}', fields)
    notices = [list(n) for n in raw['notices']]
    for r in stored(store, mid, CONFIRMED, cid):
        if r['at'] <= as_of and r['matches']:
            notices[r['notice']][2] = r['fields']['txn_ref']
    return dict(complaint=dict(raw, notices=notices), rows=rows)


def attachments(store, mid: str, case_id: str) -> dict:
    confirmed = {r['receipt_id']: r for r in stored(store, mid, CONFIRMED, case_id)}
    return dict(sources=[{k: v for k, v in t.items() if k != 'rows'} | dict(row_count=len(t['rows'])) for t in stored(store, mid, TABLE, case_id)],
                receipts=[{k: v for k, v in r.items() if k != 'text'} | dict(confirmed=confirmed.get(r['receipt_id'])) for r in stored(store, mid, RECEIPT, case_id)])


def statements(store, mid: str, case_id: str) -> list[dict]:
    confirmed = {r['statement_id']: r for r in stored(store, mid, WORDS_OK, case_id)}
    return [dict(r, confirmed=confirmed.get(r['statement_id'])) for r in stored(store, mid, WORDS, case_id)]


def claims(store, mid: str, case_id: str) -> list[dict]:
    """What a person confirmed the customer to have said, oldest first. A reading nobody confirmed is not used."""
    return [{k: r.get(k) for k in ('says', 'unsure', 'amount_vnd', 'refunded')} for r in stored(store, mid, WORDS_OK, case_id)]


def says(store, mid: str, case_id: str) -> str | None:
    rows = claims(store, mid, case_id)
    return rows[-1]['says'] if rows else None


def letters(store, mid: str, case_id: str) -> list[dict]:
    """Letters and notes about this case, oldest first. They do not move the moment the tables are read at."""
    return stored(store, mid, LETTER, case_id)


def sample_letters(case_id: str) -> list[dict]:
    return [x for x in load('mei-letters.json') if x['case_id'] == case_id]


def receipt_modes(store, mid: str, case_id: str, as_of: str) -> dict[str, int]:
    """Receipts read so far by how they were read. A typed copy or a fixture is never counted as a real read."""
    out = {}
    for r in stored(store, mid, RECEIPT, case_id):
        if r['at'] <= as_of:
            out[r['mode']] = out.get(r['mode'], 0) + 1
    return out


# ------------------------------------------------------------------------------------------------ writing
def _complaint_identity(c: Mapping) -> tuple:
    notices = sorted((at, ref or '') for _, at, ref in c['notices'])
    return c['account'], c['partner_id'], c.get('channel', 'VI'), c['amount_vnd'], notices


def create(store, state: dict, principal, body: dict) -> dict:
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'title', 'amount_vnd', 'account', 'partner_id', 'notices', 'channel'}, release)
    amount, notices, at = body.get('amount_vnd'), body.get('notices'), now()
    if type(amount) is not int or not 0 < amount < 10**12:
        raise ValueError('Số tiền phải là số nguyên dương.')
    if not isinstance(notices, list) or not 2 <= len(notices) <= 4 or any(not isinstance(n, dict) or set(n) - {'at', 'txn_ref'} for n in notices):
        raise ValueError('Cần từ 2 đến 4 thông báo trừ tiền.')
    times = [tables.instant(n.get('at')) for n in notices]
    if max(times) > at:
        raise ValueError('Thời điểm thông báo không thể ở tương lai.')
    if datetime.fromisoformat(max(times)) - datetime.fromisoformat(min(times)) > mei.WINDOW:
        raise ValueError('Các thông báo cách nhau quá 10 phút. Hãy lập khiếu nại riêng.')
    given = dict(title=_text(body.get('title') or 'Một hóa đơn, hai thông báo trừ tiền', 120, 'Tiêu đề'), account=_text(body.get('account'), 60, 'Tài khoản'),
                 partner_id=_text(body.get('partner_id'), 20, 'Đối tác').upper(), channel=_text(body.get('channel') or 'VI', 20, 'Kênh'))
    refs = [_text(n['txn_ref'], 60, 'Mã giao dịch') if n.get('txn_ref') else None for n in notices]
    mark = digest(['mei-case', given, amount, times, refs])
    cid = 'KN-' + digest([mid, request, mark])[:8].upper()
    complaint = dict(given, case_id=cid, merchant_id=mid, amount_vnd=amount, opened_at=at, as_of=at,
                     notices=[[f'TB-{cid}-{i}', t, r] for i, (t, r) in enumerate(sorted(zip(times, refs), key=lambda x: x[0]), 1)])
    payload = dict(case_id=cid, complaint=complaint, created_by=principal.account_id, at=at, simulation=True)
    identity = _complaint_identity(complaint)
    with store.transaction(mid):
        if done := _repeat(store, mid, request, mark):
            return dict(done, existing=True)
        for case in all_cases(store, mid).values():
            old = case['complaint']
            if _complaint_identity(old) == identity:
                return dict(case_id=old['case_id'], complaint=old, existing=True, version=_version(store, mid))
        return _commit(store, mid, principal, release, request, version, mark, CASE, cid, payload,
                       dict(case_id=cid, complaint=complaint, existing=False))


def attach_source(store, state: dict, principal, case_id: str, body: dict) -> dict:
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'source', 'data', 'sheet', 'file_name', 'synced_to', 'period'}, release)
    case_of(store, mid, case_id)
    source = body.get('source')
    rows = tables.read(source, body.get('data'), body.get('sheet'))
    # A table proves something only for the time or the month it covers, so the person has to state it.
    period, synced = (tables.period(body.get('period')), None) if source == 'ALLOCATION' else (None, tables.instant(body.get('synced_to')))
    mark = digest(['mei-source', case_id, source, rows, period, synced])
    number = 1 + sum(t['source'] == source for t in stored(store, mid, TABLE, case_id))
    key = f'{case_id}-{source}-{number:04d}'
    payload = dict(case_id=case_id, source=source, title=mei.SOURCES[source].title, version_no=number, rows=rows, period=period, synced_to=synced or now(),
                   file_name=_text(body.get('file_name') or 'tệp', 120, 'Tên tệp'), digest=digest(rows), created_by=principal.account_id, at=now())
    return _commit(store, mid, principal, release, request, version, mark, TABLE, key, payload,
                   {k: v for k, v in payload.items() if k != 'rows'} | dict(row_count=len(rows)))


def attach_receipt(store, state: dict, principal, case_id: str, body: dict, reading: dict, fields: dict) -> dict:
    """Keep what was read as a draft. It is not used before a person confirms it."""
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'data', 'sample', 'typed'}, release)
    mark = digest(['mei-receipt', case_id, reading['mode'], reading['digest']])
    rid = 'BN-' + digest([mid, request, mark])[:12]
    payload = dict(receipt_id=rid, case_id=case_id, mode=reading['mode'], provider=reading['provider'], digest=reading['digest'], text=reading['text'],
                   confidence=reading['confidence'], read_ms=reading['read_ms'], cost=RECEIPT_COST, fields=fields, created_by=principal.account_id, at=now())
    return _commit(store, mid, principal, release, request, version, mark, RECEIPT, rid, payload, payload)


def confirm_receipt(store, state: dict, principal, case_id: str, receipt_id: str, body: dict) -> dict:
    """The confirmed receipt can only tie a notice to the entry it names. It never counts as a charge."""
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'amount_vnd', 'at', 'txn_ref'}, release)
    draft = next((r for r in stored(store, mid, RECEIPT, case_id) if r['receipt_id'] == receipt_id), None)
    if draft is None:
        raise KeyError('unknown receipt')
    if type(body.get('amount_vnd')) is not int or body['amount_vnd'] <= 0:
        raise ValueError('Số tiền phải là số nguyên dương.')
    fields = dict(amount_vnd=body['amount_vnd'], at=tables.instant(body.get('at')), txn_ref=_text(body.get('txn_ref'), 60, 'Mã giao dịch'))
    known = assemble(store, mid, case_of(store, mid, case_id), now())['complaint']
    gap = lambda i: abs(datetime.fromisoformat(known['notices'][i][1]) - datetime.fromisoformat(fields['at']))
    free = [i for i, n in enumerate(known['notices']) if n[2] in (None, fields['txn_ref'])]
    place = min(free, key=lambda i: (known['notices'][i][2] is None, gap(i))) if free else None
    fits = place is not None and fields['amount_vnd'] == known['amount_vnd'] and gap(place) <= mei.WINDOW
    mark = digest(['mei-receipt-ok', receipt_id, fields])
    payload = dict(receipt_id=receipt_id, case_id=case_id, mode=draft['mode'], fields=fields, matches=fits, notice=place if fits else None,
                   edited=sorted(k for k in fields if draft['fields'].get(k) not in (None, fields[k])), confirmed_by=principal.account_id, at=now())
    return _commit(store, mid, principal, release, request, version, mark, CONFIRMED, receipt_id, payload, payload)


def attach_words(store, state: dict, principal, case_id: str, body: dict, reading: dict) -> dict:
    """Keep the customer's own words with what the model read in them, as a draft."""
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'text'}, release)
    case_of(store, mid, case_id)
    text = words(body)
    mark = digest(['mei-words', case_id, text])                      # the model may read twice, the request is still the same one
    key = 'LK-' + digest([mid, request, mark])[:12]
    payload = dict(reading, statement_id=key, case_id=case_id, text=text, created_by=principal.account_id, at=now())
    return _commit(store, mid, principal, release, request, version, mark, WORDS, key, payload, payload)


def attach_letter(store, state: dict, principal, case_id: str, body: dict) -> dict:
    """A reply or a note somebody wrote about the case. Kept as it is: the agent reads it, code decides what it may prove."""
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'sender', 'subject', 'text', 'sample'}, release)
    case_of(store, mid, case_id)
    if body.get('sample') is True:
        given = [{k: x[k] for k in ('sender', 'subject', 'text', 'at')} for x in sample_letters(case_id)]
        if not given:
            raise KeyError('no sample')
        if any(x['prepared'] for x in letters(store, mid, case_id)):
            raise ValueError('Đã nạp thư mẫu của ca này.')
    else:
        if body.get('sender') not in mei_agent.SENDERS:
            raise ValueError('Chọn người viết thư.')
        squeeze = lambda v: ' '.join(v.split()) if isinstance(v, str) else ''
        given = [dict(sender=body['sender'], subject=_text(squeeze(body.get('subject')) or 'Không có tiêu đề', 160, 'Tiêu đề'),
                      text=_text(squeeze(body.get('text')), 3000, 'Nội dung thư', 5))]
    mark = digest(['mei-letter', case_id, given])
    base = 'THU-' + digest([mid, request, mark])[:8].upper()
    received = now()
    rows = [dict(x, at=x.get('at', received), received_at=received, letter=f'{base}-{i}', case_id=case_id,
                 prepared='at' in x, created_by=principal.account_id) for i, x in enumerate(given, 1)]
    return _commit(store, mid, principal, release, request, version, mark, LETTER, rows[0]['letter'], rows[0], dict(case_id=case_id, letters=rows),
                   [(LETTER, r['letter'], r, 0) for r in rows[1:]])


def words(body: dict) -> str:
    text = body.get('text')
    return _text(' '.join(text.split()) if isinstance(text, str) else '', 1000, 'Lời khách', 5)


def confirm_words(store, state: dict, principal, case_id: str, statement_id: str, body: dict) -> dict:
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'says'}, release)
    draft = next((r for r in stored(store, mid, WORDS, case_id) if r['statement_id'] == statement_id), None)
    if draft is None:
        raise KeyError('unknown statement')
    if body.get('says') not in (None, *complaint_words.SAYS):
        raise ValueError('Chọn điều khách nói.')
    mark = digest(['mei-words-ok', statement_id, body.get('says')])
    payload = dict(statement_id=statement_id, case_id=case_id, says=body.get('says'), changed=body.get('says') != draft['says'],
                   unsure=draft['unsure'] and not body.get('says'), amount_vnd=draft['amount_vnd'], refunded=draft['refunded'], confirmed_by=principal.account_id, at=now())
    return _commit(store, mid, principal, release, request, version, mark, WORDS_OK, statement_id, payload, payload)
