"""Was the customer charged twice? MEI's way of weighing sources, run on the records C03 already holds.

It opens when the engine reports a duplicate capture, or when a support ticket says the customer was charged twice. A ticket only opens
the question, it proves nothing. The gateway export, refunds, the order written on each payment and the partner's payout lines become the
sources of ``mei``; C01's coverage says which of them may be used. Replies people wrote are read by ``mei_agent`` under its own checks.

The engine keeps every amount and every finding. A different answer here is reported next to it, for a person.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import datetime, timezone
import re

from backend.agents.people import fold
from backend.agents.pii import mask_narrative
from backend.common.canonical import digest
from backend.financial_intelligence.context import assess_capabilities
from backend.financial_intelligence.matching import CAPTURE_OK, norm_name

from . import mei, mei_agent
from .evidence_graph import Row, build
from .fallback import _money

DOUBLE_VERSION = 'double-charge-v1'
LETTER_KIND = 'CaseLetter'
RISK_FROM = 30_000      # chance of being wrong x amount: from here one source is not enough and a second one is asked for
CLAIMED = re.compile(r'\b(?:tru|thu|thanh toan|charge)(?: tien)? (?:hai|2) lan\b|\b(?:hai|2) (?:lan|thong bao|khoan|giao dich)\b[^.;]{0,25}\btru\b'
                     r'|\b(?:tru|thu)(?: tien)? trung\b|\bdouble charge')
TITLES = {'LEDGER': ('Giao dịch trên cổng thanh toán', 'payment_provider'), 'BANK': ('Bảng kê hoặc báo có của đối tác', 'payment_provider'),
          'REVERSALS': ('Danh sách hoàn tiền', 'payment_provider'), 'ALLOCATION': ('Mã đơn trên hệ thống bán hàng', 'accountant'),
          'INVOICES': ('Mã đơn cổng thanh toán ghi nhận', 'payment_provider')}
ANSWERS = {**mei.HYPOTHESES, 'PARTS': 'Khách trả một đơn làm nhiều lần, tổng không vượt giá trị đơn'}
STATEMENT = 'Sao kê của khách trong ngày giao dịch, hoặc xác nhận của ngân hàng khách.'


# ------------------------------------------------------------------------------------------------ letters
def letters(store, merchant_id: str, case_key: str) -> list[dict]:
    rows = [r['payload'] for r in store.list('Z4b', LETTER_KIND, merchant_id)]
    return sorted((r for r in rows if r['case_key'] == case_key), key=lambda r: (r['at'], r['letter']))


def attach_letter(store, merchant_id: str, case_key: str, actor: str, body: Mapping) -> dict:
    """Keep a reply as it was written. Who wrote it decides what it may prove, so the accountant has to say."""
    squeeze = lambda value: ' '.join(value.split()) if isinstance(value, str) else ''
    sender, text, subject = body.get('sender'), squeeze(body.get('text')), squeeze(body.get('subject')) or 'Không có tiêu đề'
    if sender not in mei_agent.SENDERS:
        raise ValueError('Chọn người viết thư.')
    if not 5 <= len(text) <= 3000 or len(subject) > 160:
        raise ValueError('Nội dung thư cần từ 5 đến 3000 ký tự, tiêu đề tối đa 160 ký tự.')
    key = 'THU-' + digest([merchant_id, case_key, sender, subject, text])[:8].upper()
    with store.transaction(merchant_id):
        if saved := store.get('Z4b', LETTER_KIND, merchant_id, key):
            return saved                             # the same reply pasted twice is one reply
        row = dict(letter=key, case_key=case_key, sender=sender, subject=subject, text=text, at=datetime.now(timezone.utc).isoformat(), created_by=actor)
        store.put('Z4b', LETTER_KIND, merchant_id, key, row, 'investigation', 0)
        store.audit(merchant_id, actor, 'case_letter_added', case_key, dict(letter=key, sender=sender))
    return row


# ------------------------------------------------------------------------------------------------ records -> sources
def trigger(scope) -> dict | None:
    """Why the question is open for this case, or None. Only a case about one order has it."""
    if len(scope.orders) != 1:
        return None
    order = scope.orders[0].order_id
    tickets = [row.ref.short() for row in scope._ctx.snapshot.records('ops_tickets') if row.merchant_id == scope.case.merchant_id
               and row.get('order_id') == order and CLAIMED.search(fold(f"{row.get('symptom') or ''}. {row.get('latest_note') or ''}"))]
    found = any(f.code == 'DUPLICATE_CAPTURE' for f in scope.findings)
    return dict(by='finding' if found else 'ticket', tickets=tickets) if found or tickets else None


def _payments(scope, order: str, by: str) -> tuple[list, int] | None:
    """The charges in question and their amount. Notifications of one provider transaction already count once in the engine's index."""
    ix = scope._index
    ours = lambda p: order in (ix.pay_order.get(p.key), p.get('order_id')) or order in ix.pay_conflict.get(p.key, ())
    single = [p for p in ix.payments.values() if p.key not in ix.payment_alias]
    own = [p for p in single if ours(p) and p.get('status') in CAPTURE_OK]
    amounts = [p.get('amount_vnd') for p in own]
    repeated = [a for a in amounts if amounts.count(a) > 1]
    if by == 'finding' and not repeated:
        return None                                  # overpaid by unequal parts: the engine's refund answer already covers it
    amount = max(repeated or amounts, default=ix.orders[order].get('customer_payable_vnd'))
    own = [p for p in own if p.get('amount_vnd') == amount]
    if len(own) < 2:
        # The other charge may sit on another order, on none, or still be pending.
        near = lambda p: any(abs(p.get('initiated_at') - q.get('initiated_at')) <= mei.WINDOW for q in own)
        payers = {norm_name(p.get('payer_name')) for p in own} - {''}
        own += [p for p in single if p not in own and p.get('amount_vnd') == amount and (
            ours(p) and p.get('status') in ('pending', 'held') or p.get('status') in CAPTURE_OK and norm_name(p.get('payer_name')) in payers and near(p))]
    return sorted(own, key=lambda p: (p.get('initiated_at'), p.key)), amount


def _sources(scope, order: str, pays: list, amount: int):
    """The records as MEI rows, and which sources C01's coverage lets it use. Being there is proof with partial coverage, absence is not."""
    ix, ctx, mid = scope._index, scope._ctx, scope.case.merchant_id
    now, can = ctx.as_of.isoformat(), assess_capabilities(ctx.snapshot, ctx.as_of_date)
    name = {p.key: p.get('provider_txn_id') or p.key for p in pays}
    if len(set(name.values())) < len(name):          # two partners may use the same number
        name = {key: key for key in name}
    refs = {name[p.key]: [p.ref.short()] for p in pays}
    done = [p for p in pays if p.get('status') in CAPTURE_OK]
    first = min((p.get('initiated_at') for p in pays), default=ix.orders[order].get('order_time') or ctx.as_of)
    period, rows, ready = first.isoformat()[:7], [], {}

    def add(kind, key, ref, **fields):
        rows.append(Row(mid, kind, key, fields, ref))

    for p in pays:
        add('mei_ledger', p.key, p.ref.short(), account=order, txn_id=name[p.key], amount_vnd=amount, at=p.get('initiated_at').isoformat(),
            status='completed' if p in done else 'pending')
    ready['LEDGER'] = can['capture_absence'].available or len(done) > 1

    # The partner's payout, or the credit of a direct transfer, is a second party that saw the charge.
    credits, paid = {pid: line for line, pid in ix.bank_payment.items()}, {}
    for p in done:
        line = next((x for x in ix.lines_by_payment.get(p.key, ()) if x.get('line_type') == 'sale'), None)
        if line or p.key in credits:
            paid[name[p.key]] = (line.ref.short() if line else f'bank_statement:{credits[p.key]}', p.get('initiated_at'))
    known = {(p.get('provider_code'), p.get('provider_txn_id')) for p in ix.payments.values()}
    for line in ix.lines_by_order.get(order, ()):    # paid out by the partner, unknown to the gateway export
        txn = line.get('provider_txn_id')
        if line.get('line_type') == 'sale' and txn and (line.get('provider_code'), txn) not in known and line.get('amount_vnd') == amount:
            paid[txn] = (line.ref.short(), first)
            refs.setdefault(txn, []).append(line.ref.short())
            add('mei_invoices', f'{line.key}/ref', line.ref.short(), txn_id=txn, invoice_id=order, obligation_id=order)
    for txn, (ref, at) in paid.items():
        add('mei_bank', txn, ref, account=order, txn_id=txn, amount_vnd=amount, at=at.isoformat())
    listed = all(name[p.key] in paid for p in done)
    ready['BANK'] = bool(paid) and listed and (len(paid) > 1 or can['payout_absence'].available)

    back = {name[p.key]: 0 for p in done}
    for oid in {ix.pay_order.get(p.key) for p in done} - {None}:
        for refund in ix.refunds_by_order.get(oid, ()):
            pid = ix.payment_alias.get(refund.get('payment_id'), refund.get('payment_id'))
            if pid not in name:
                continue
            status = {'completed': 'completed', 'pending': 'pending'}.get(refund.get('status'), 'failed')
            add('mei_reversals', refund.key, refund.ref.short(), txn_id=name[pid], amount_vnd=refund.get('amount_vnd'), status=status)
            refs.setdefault(name[pid], []).append(refund.ref.short())
            back[name[pid]] += refund.get('amount_vnd') if status == 'completed' else 0
    unclear = any(ref.startswith('refunds:') for ref in ix.money_conflicts.get(order, ()))
    # "Not returned" needs the whole list. "Returned in full" needs only the receipts.
    ready['REVERSALS'] = not unclear and (can['refund_absence'].available or len(done) > 1 and sum(v < amount for v in back.values()) <= 1)

    for p in pays:
        told = ix.order_by_ref.get(p.get('provider_order_ref')) if p.get('provider_order_ref') else None
        if p.get('order_id') in ix.orders:
            add('mei_allocation', p.key, p.ref.short(), txn_id=name[p.key], invoice_id=p.get('order_id'), period=period)
        if told:
            add('mei_invoices', p.key, p.ref.short(), txn_id=name[p.key], invoice_id=told, obligation_id=told)
    ready['ALLOCATION'] = ready['INVOICES'] = bool(pays)
    for source, usable in ready.items():
        if usable:
            add('mei_state', source, 'coverage', source=f'{source}:FINORA', synced_to=now, period=period)
    # Two notices is what the question is about, also when the export shows one charge or none.
    times = [p.get('initiated_at') for p in pays] + [first] * (2 - len(pays))
    notices = tuple((f'TB-{i}', at.isoformat(), None) for i, at in enumerate(times, 1))
    return build(rows, now), mei.Complaint(order, mid, order, amount, 'FINORA', notices, now), refs


def _parts(scope, order: str, pays: list) -> bool:
    """Several payments that together do not exceed the order are how it was paid, not a second charge."""
    ix, done = scope._index, [p for p in pays if p.get('status') in CAPTURE_OK]
    owed = ix.orders[order].get('customer_payable_vnd')
    return (len(done) > 1 and owed is not None and all(ix.pay_order.get(p.key) == order and p.key not in ix.pay_conflict for p in done)
            and sum(p.get('amount_vnd') for p in ix.captures(order) if p.get('status') in CAPTURE_OK) <= owed)


# ------------------------------------------------------------------------------------------------ the answer
def check(scope, notes: Iterable[Mapping] = (), *, llm=None, mode: str = 'off', known: Iterable[str] = ()) -> dict | None:
    """The answer with its sources, what is missing and whom to ask. None when the question does not arise."""
    why = trigger(scope)
    order = why and scope.orders[0].order_id
    found = _payments(scope, order, why['by']) if why and order in scope._index.orders else None
    if found is None:
        return None
    pays, amount = found
    index, complaint, refs = _sources(scope, order, pays, amount)
    engine = any(f.code == 'DUPLICATE_CAPTURE' for f in scope.findings)
    out = dict(version=DOUBLE_VERSION, **why, amount_vnd=amount, letters_used=[], letters_refused=[], letter_agent=None, letters_clash=False, disputed=False)
    if _parts(scope, order, pays):
        return _tell(dict(out, verdict='PARTS', provisional=None, charged_times=len(pays), refs=[p.ref.short() for p in pays], sources=[],
                          missing=[], conflict=False, waiting=False, differs=engine))
    memory = mei.Memory()
    # Every source is already on file, so both sides are always read. What costs something is asking a person for one more.
    run = lambda findings=None: mei.investigate(index, complaint, memory, cross_check=True, read_all=True, findings=findings)
    ran, notes = run(), list(notes)
    if notes and mode == 'live' and llm is not None:
        hidden = [dict(x, text=mask_narrative(x['text'], known_values=known), subject=mask_narrative(x['subject'], known_values=known)) for x in notes]
        read = mei_agent.trace(index, complaint, ran['result'], hidden, llm=llm, mode=mode)
        out.update(letter_agent=read['status'], letters_clash=bool(read['clash']), letters_refused=[dict(x, why=mei_agent.REFUSED[x['reason']]) for x in read['refused']])
        if read['findings']:
            ran = run(read['findings'])
            out['letters_used'] = [dict(letter=f['letter'], sender=mei_agent.SENDERS[f['sender']][0], says=mei_agent.SAY[f['value']], quote=f['quote'])
                                   for f in (*ran['letters_used'], *ran['disputed'])]
            out['disputed'] = bool(ran['disputed'])
    result, verdict = ran['result'], ran['result']['verdict']
    doubt = memory.doubt(complaint, verdict if verdict in mei.LINKED else mei.LINKED[0], 'ALLOCATION')
    missing = [dict(source=m['source'], what=f"{TITLES[m['source']][0]}, để xác định {mei._NEEDS[mei.SOURCES[m['source']].answers]}.", holder=TITLES[m['source']][1])
               for m in result['missing']]
    if result['needs'] == 'charges' or (result['provisional'] == 'charges' and doubt * amount >= RISK_FROM):
        missing.append(dict(source='CUSTOMER', what=STATEMENT, holder='bank'))
    elif result['provisional'] == 'links' and doubt * amount >= RISK_FROM:
        missing.append(dict(source='INVOICES', what=f"{TITLES['INVOICES'][0]} cho từng giao dịch, để đối chiếu độc lập.", holder='payment_provider'))
    used = sorted({ref for txn in result['txns'] for ref in refs.get(txn, ())})
    return _tell(dict(out, verdict=verdict, provisional=result['provisional'], charged_times=result['charged_times'],
                      refs=used or [p.ref.short() for p in pays], sources=[dict(title=TITLES[s['source']][0], status=s['status']) for s in ran['steps']],
                      missing=missing, conflict=result['needs'] == 'conflict',
                      waiting=any(r.kind == 'mei_reversals' and r.fields['status'] == 'pending' for r in index.rows.values()),
                      # An answer still open is not a different answer.
                      differs=engine != (verdict == 'DOUBLE_CHARGE') if verdict else engine and result['needs'] == 'conflict'))


def _tell(out: dict) -> dict:
    """Vietnamese for the accountant, written by code from the answer alone."""
    verdict, amount = out['verdict'], _money(out['amount_vnd'])
    asked = 'Khách báo bị trừ tiền hai lần. ' if out['tickets'] else ''
    if verdict:
        text = f"{asked}{'Kết luận tạm' if out['provisional'] else 'Đã đối chiếu'}: {ANSWERS[verdict][0].lower()}{ANSWERS[verdict][1:]}. {'Số tiền' if verdict == 'NOTICE_REPEATED' else 'Mỗi lần'} {amount}."
        text += {'charges': ' Mới có một nguồn ghi số lần thu.', 'links': ' Mới có một nguồn ghi mỗi giao dịch trả cho đơn nào.',
                 'letter': ' Kết luận dựa vào thư trả lời, cần chứng từ gốc.', 'disputed': ' Có thư nói khác các bảng, cần hỏi lại.'}.get(out['provisional'], '')
    elif out['letters_clash']:
        text = f'{asked}Các thư trả lời nói khác nhau về khoản {amount}. Chưa kết luận, cần hỏi lại từng bên.'
    elif out['conflict']:
        text = f'{asked}Các nguồn đang nói khác nhau về khoản {amount}. Chưa kết luận, cần hỏi lại từng bên.'
    elif out['waiting']:
        text = f'{asked}Đã thu {out["charged_times"] or "chưa rõ mấy"} lần, mỗi lần {amount}. Yêu cầu hoàn đang chờ kết quả, chưa lập yêu cầu mới.'
    else:
        text = f'{asked}Chưa đủ chứng từ để biết khoản {amount} đã thu mấy lần và trả cho đơn nào.'
    question = None
    if out['differs']:
        question = ('Đối soát báo thu trùng nhưng phần kiểm chéo chưa xác nhận. Kiểm tra từng giao dịch trước khi hoàn tiền?' if verdict != 'DOUBLE_CHARGE'
                    else 'Phần kiểm chéo thấy thu trùng nhưng đối soát chưa ghi nhận. Hai giao dịch này có cùng trả một đơn không?')
    elif out['conflict'] or out['disputed'] or out['letters_clash']:
        question = 'Các bên nắm chứng từ xác nhận thế nào về hai giao dịch này?'
    return dict(out, title=ANSWERS.get(verdict, 'Chưa kết luận'), text=text, question=question)


def brief(found: Mapping) -> dict:
    """What the agent and its reviewer are told: the checked answer, not the letters."""
    return {k: found[k] for k in ('verdict', 'title', 'provisional', 'charged_times', 'amount_vnd', 'refs', 'conflict', 'differs')}


def add_to(report, found: dict):
    """Put the answer next to the report. The engine's codes, status and amounts stay as they are."""
    told = {audience: f"{text} {found['text']}".strip() for audience, text in report.explanation.items()}
    asked = [*report.questions_for_accountant, *([found['question']] if found['question'] else [])]
    return replace(report, explanation=told, questions_for_accountant=asked, trace={**report.trace, 'double_charge': found},
                   missing_data=[*report.missing_data, *(dict(what=m['what'], holder=m['holder']) for m in found['missing'])],
                   ai_assessment='alternative_suspected' if found['differs'] and report.source == 'ai' else report.ai_assessment)
