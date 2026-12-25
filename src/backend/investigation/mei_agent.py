"""The investigation agent inside MEI. Rules settle what the tables settle. The agent traces what people wrote.

It runs on Finora's own agent loop: bounded rounds, scoped read-only tools, masking and a schema. What it brings back is a claim.
Code accepts a claim only with a real quote, from someone who can know, about this case, and only if a second blind reading of the
same letter says the same. Accepted claims go to the rules of ``mei``, which still count, compute and decide.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping

from backend.agents.llm import LLM, OpenAICompatibleLLM, ai_mode
from backend.agents.pii import REDACTED, mask_narrative
from backend.agents.prompts import load_prompt
from backend.agents.runner import ReadTool, run_agent

from . import mei

# Who can know what. A customer's or a clerk's account of it is read, and proves nothing.
SENDERS = {'GATEWAY': ('Đội vận hành cổng thanh toán', ('charges', 'reversal')), 'BANK': ('Ngân hàng của khách', ('charges',)),
           'RECON': ('Bộ phận đối soát', ('links',)), 'SELLER': ('Kế toán bên bán', ('links',)),
           'SUPPORT': ('Chăm sóc khách hàng', ()), 'CUSTOMER': ('Khách hàng', ())}
VALUES = {'charges': ('one', 'two'), 'reversal': ('returned', 'not_returned'), 'links': ('same', 'different')}
SAY = {'one': 'chỉ thu một lần', 'two': 'thu hai lần', 'returned': 'đã hoàn', 'not_returned': 'chưa hoàn khoản nào',
       'same': 'hai giao dịch trả cùng một khoản', 'different': 'hai giao dịch trả hai khoản khác nhau'}
REFUSED = {'UNSURE': 'người viết chưa chắc', 'NO_QUOTE': 'câu trích không có trong thư', 'NOT_ENTITLED': 'người viết không phải bên nắm thông tin này',
           'OTHER_CASE': 'thư không nhắc tới giao dịch của khiếu nại này', 'SECOND_READING': 'lần đọc độc lập không thấy ý này',
           'CLASH': 'có thư khác nói ngược lại', 'NO_ENTRY': 'thư không nêu đủ mã giao dịch', 'BAD_VALUE': 'ý không hợp lệ', 'OLD': 'thư viết trước giao dịch'}
_T = lambda n: {'type': 'string', 'maxLength': n}
_O = lambda **p: {'type': 'object', 'additionalProperties': False, 'required': list(p), 'properties': p}
SCHEMA = _O(findings={'type': 'array', 'maxItems': 6, 'items': _O(about={'enum': list(VALUES)}, value={'enum': [v for x in VALUES.values() for v in x]}, letter=_T(60),
            quote=_T(600), txns={'type': 'array', 'maxItems': 4, 'items': _T(80)}, chac_chan={'type': 'boolean'})},
            next_question=_O(to=_T(120), question=_T(400)), summary=_T(600))
CHECK = _O(**{k: {'enum': [*v, 'unknown']} for k, v in VALUES.items()})
MAX_LETTERS, TIMEOUT = 30, 60.0


def _flat(text: str) -> str:
    return ' '.join(unicodedata.normalize('NFC', text).casefold().split())


def names(text: str, code: str) -> bool:
    """The whole code, or its last four or more digits written on their own ("giao dịch đuôi 4821")."""
    if re.search(rf'(?<![\w-]){re.escape(code.casefold())}(?![\w-])', text.casefold()):
        return True
    tail = re.search(r'\d{4,}$', code)
    return bool(tail) and any(tail[0].endswith(n) for n in re.findall(r'(?<![\w-])\d{4,}(?![\w-])', text))


def entries(index, complaint: mei.Complaint) -> list[str]:
    """Every entry of this account near the notices, also from a table that is behind, and the references on the notices."""
    found = {ref for _, _, ref in complaint.notices if ref}
    for source in ('LEDGER', 'BANK'):
        found |= {r.fields['txn_id'] for r in mei.observe(index, complaint, source)['rows']}
    return sorted(found)


def _tools(index, complaint, shown: Mapping[str, dict], txns: list[str], opened: list[str]) -> list[ReadTool]:
    head = lambda x: {k: x[k] for k in ('letter', 'sender_role', 'at', 'subject')}

    def search(_, args):
        words = [w for w in _flat(args['query']).split() if len(w) > 1]
        score = lambda x: sum(w in _flat(f"{x['subject']} {x['letter_text']}") for w in words)
        return dict(letters=[head(x) for x in sorted(shown.values(), key=lambda x: (-score(x), x['at'])) if score(x)][:8])

    def read(_, args):
        opened.append(args['ref'])
        return shown[args['ref']]

    def table(_, args):
        seen = mei.observe(index, complaint, args['source'], tuple(txns))
        return dict(source=args['source'], usable=seen['status'], rows=[dict(r.fields) for r in seen['rows']][:8])

    one = lambda name, extra: {'type': 'object', 'additionalProperties': False, 'required': [name], 'properties': {name: extra}}
    return [ReadTool('search_letters', 'Tìm thư theo từ khóa hoặc mã. Trả tiêu đề, chưa phải nội dung.', one('query', _T(120)), search),
            ReadTool('read_letter', 'Đọc nội dung một thư theo mã thư.', one('ref', _T(60)), read, frozenset(shown)),
            ReadTool('read_table', 'Xem một sổ đang ghi gì cho khiếu nại này và có dùng được không.', one('source', {'enum': list(mei.SOURCES)}), table)]


def _ours(complaint: mei.Complaint, txns: Iterable[str], text: str) -> bool:
    return names(text, complaint.case_id) or any(names(text, t) for t in txns)


def _written(complaint: mei.Complaint, text: str, txns: Iterable[str], given: Iterable[str]) -> list[str]:
    """Entries the letter really names. An entry no table has is allowed when the letter writes it out."""
    return sorted({t for t in txns if names(text, t)} | {g for g in given if re.search(r'\d', g) and g != complaint.case_id and _flat(g) in _flat(text)
                                                         and not any(t.endswith(g) for t in txns)})


def trace(index, complaint: mei.Complaint, result: Mapping, letters: Iterable[Mapping], *, llm: LLM | None = None, mode: str | None = None) -> dict:
    """``letters``: letter, sender, at, subject, text. Returns accepted findings by question, and why the others were refused."""
    mode, out = mode or ai_mode(), dict(status='OFF', model=None, findings={}, refused=[], clash=[], opened=[], summary='', next_question=None, rounds=0)
    if mode != 'live':
        return dict(out, reason='MODEL_OFF')
    shown, hidden = {}, 0
    for x in sorted(letters, key=lambda x: x['at'])[-MAX_LETTERS:]:
        text, subject = mask_narrative(x['text']), mask_narrative(x['subject'])
        if REDACTED in (text, subject):
            hidden += 1                              # it may name a person, so it never leaves the machine
            continue
        shown[x['letter']] = dict(letter=x['letter'], sender_role=SENDERS[x['sender']][0], at=x['at'], subject=subject, letter_text=text)
    out['hidden'] = hidden
    if not shown:
        return dict(out, reason='NOTHING_TO_READ')
    llm = llm or OpenAICompatibleLLM.from_env()
    if llm is None:
        return dict(out, reason='MODEL_NOT_CONFIGURED')
    llm = llm.with_text_tools() if hasattr(llm, 'with_text_tools') else llm
    senders, txns, opened, mid = {x['letter']: x['sender'] for x in letters}, entries(index, complaint), [], complaint.merchant_id
    need = result['needs'] if result['needs'] != 'conflict' else 'links' if result['charged_times'] is not None else 'charges'
    context = dict(khieu_nai=dict(ma=complaint.case_id, so_tien=complaint.amount_vnd, thong_bao=[at for _, at, _ in complaint.notices]), giao_dich=txns,
                   con_thieu=dict(cau_hoi=need, dang_mau_thuan=result['needs'] == 'conflict') if need else 'Quy tắc đã đủ. Tìm xem có thư nào nói khác không.',
                   ket_luan_quy_tac=result['verdict'], thu=[{k: x[k] for k in ('letter', 'sender_role', 'at', 'subject')} for x in shown.values()])
    answer = run_agent(load_prompt('mei-trace'), merchant_id=mid, context=context, schema=SCHEMA, fallback=lambda reason: {},
                       tools=_tools(index, complaint, shown, txns, opened), llm=llm, mode='live', timeout=TIMEOUT)
    out.update(model=answer.model, prompt_version=answer.prompt_version, rounds=answer.trace['rounds'], opened=list(dict.fromkeys(opened)))
    if answer.source != 'ai':
        return dict(out, status='FAILED', reason=answer.trace['stop_reason'])
    said = answer.payload
    out.update(status='DONE', reason=None, summary=said['summary'], next_question=said['next_question'] if said['next_question']['question'].strip() else None)
    # The second reading is blind: one letter at a time, without the first answer. It covers every letter that could matter, also those the agent skipped.
    second, first = {}, complaint.last.isoformat()
    useful = [k for k, x in shown.items() if SENDERS[senders[k]][1] and _ours(complaint, txns, x['subject'] + ' ' + x['letter_text'])]
    for k in useful:
        check = run_agent(load_prompt('mei-check'), merchant_id=mid, context=dict(giao_dich=txns, thu=shown[k]), schema=CHECK, fallback=lambda reason: {}, llm=llm, mode='live', timeout=30.0)
        if check.source == 'ai':
            second[k] = check.payload
    out['second_reading'] = second
    kept = {}
    for f in said['findings']:
        k, about = f['letter'], f['about']
        letter = shown.get(k)
        body = letter and f"{letter['subject']} {letter['letter_text']}"
        given = letter and _written(complaint, body, txns, f['txns'])
        why = ('NO_QUOTE' if not letter or not f['quote'].strip() or _flat(f['quote']) not in _flat(body) else 'BAD_VALUE' if f['value'] not in VALUES[about] else
               'NOT_ENTITLED' if about not in SENDERS[senders[k]][1] else 'UNSURE' if not f['chac_chan'] else 'OTHER_CASE' if k not in useful else
               'OLD' if letter['at'] < first else 'SECOND_READING' if second.get(k, {}).get(about) != f['value'] else
               'NO_ENTRY' if (f['value'] == 'two' and len(given) < 2) or (f['value'] in ('one', 'returned') and not given) else None)
        if why:
            out['refused'].append(dict(letter=k, about=about, value=f['value'], reason=why))
            continue
        if f['value'] == 'returned':
            given = [t for t in given if t in f['txns'] or any(t.endswith(g) for g in f['txns'])]
        kept.setdefault(about, []).append(dict(about=about, value=f['value'], letter=k, sender=senders[k], at=letter['at'], quote=f['quote'].strip(), txns=given))
    for about, rows in kept.items():
        best = max(rows, key=lambda r: r['at'])
        # A later letter from the same side replaces its earlier one. Two sides that disagree are for a person.
        other = sorted(k for k, said_ in second.items() if about in SENDERS[senders[k]][1] and said_[about] not in ('unknown', best['value'])
                       and not (senders[k] == best['sender'] and shown[k]['at'] < best['at']))
        if other:
            out['refused'].append(dict(letter=best['letter'], about=about, value=best['value'], reason='CLASH'))
            out['clash'].append(dict(about=about, letters=[best['letter'], *other]))
        elif about == 'reversal' and best['value'] == 'returned' and len(best['txns']) != 1:
            out['refused'].append(dict(letter=best['letter'], about=about, value=best['value'], reason='NO_ENTRY'))
        else:
            out['findings'][about] = best
    return out
