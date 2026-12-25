"""Where the people and the tables contradict each other, and the question that would settle it.

Everybody may be wrong: the customer, the receipt, each table. So a clash never picks a winner here. It names both sides
and asks one person one thing that can be checked. The model only turns the customer's text into claims; code compares them.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

from . import mei, mei_agent

CUSTOMER = 'Khách hàng'


def _money(n: int) -> str:
    return f'{n:,}'.replace(',', '.') + ' đồng'


def _source(name: str) -> str:
    title = mei.SOURCES[name].title
    return title[0].lower() + title[1:]


def questions(complaint: mei.Complaint, out: Mapping, records: Mapping, claims: Iterable[Mapping] = (), receipts: Iterable[Mapping] = ()) -> list[dict]:
    """``records``: rows by id. ``claims``: confirmed statements, oldest first. ``receipts``: confirmed receipts."""
    result, claims, found = out['result'], list(claims), []
    verdict, last = result['verdict'], claims[-1] if claims else {}
    says, txns = last.get('says'), list(result['txns'])
    rows = [records[i] for i in result['conflicting_ids'] if i in records]

    def ask(kind, to, left, right, question):
        found.append(dict(kind=kind, to=to, between=[left, right], question=question))

    bills = {}
    for r in rows:
        if r.kind in ('mei_allocation', 'mei_invoices'):
            bills.setdefault(r.fields['txn_id'], {})[r.kind] = r.fields['invoice_id']
    for txn, by in sorted(bills.items()):
        if len(by) == 2 and len(set(by.values())) == 2:
            for source, kind in (('ALLOCATION', 'mei_allocation'), ('INVOICES', 'mei_invoices')):
                ask('TABLES', mei.SOURCES[source].provider, f'{_source("ALLOCATION")} ghi {by["mei_allocation"]}', f'{_source("INVOICES")} ghi {by["mei_invoices"]}',
                    f'Giao dịch {txn} trả cho hóa đơn nào? Bên mình đang ghi {by[kind]}, bên kia ghi khác. Nhờ kiểm tra chứng từ gốc.')
    charged = {name: {r.fields['txn_id'] for r in rows if r.kind == kind} for name, kind in (('LEDGER', 'mei_ledger'), ('BANK', 'mei_bank'))}
    read = {s['source'] for s in out['steps'] if s['status'] == mei.OK}
    if set(charged) <= read and charged['LEDGER'] != charged['BANK']:
        for name, other in (('LEDGER', 'BANK'), ('BANK', 'LEDGER')):
            for txn in sorted(charged[other] - charged[name]):
                ask('COUNT', mei.SOURCES[name].provider, f'{_source(other)} có {txn}', f'{_source(name)} không có', f'Vì sao giao dịch {txn} không có trong {_source(name)}?')
    if result['needs'] == 'conflict' and result['charged_times'] is None and not any(charged.values()):
        titles = ' và '.join(_source(name) for name in charged if name in read)
        ask('NO_CHARGE', CUSTOMER, 'khách nhận thông báo trừ tiền', f'{titles} không có khoản thu nào khớp',
            'Nhờ khách kiểm lại tài khoản, số tiền và thời điểm, và gửi ảnh thông báo thấy đủ mã giao dịch.')
    if out.get('incomplete'):
        gone = ', '.join(out['incomplete']['missing'])
        ask('INCOMPLETE', mei.SOURCES[out['incomplete']['source']].provider, f'thông báo và {_source("BANK")} có {gone}', f'{_source("LEDGER")} không có',
            f'Vì sao giao dịch {gone} không có trong {_source("LEDGER")} dù sổ báo đã cập nhật?')
    for f in out.get('disputed') or ():                        # the tables answered, a letter that passed every check says otherwise
        ask('LETTER', mei_agent.SENDERS[f['sender']][0], f'thư {f["letter"]} viết: "{f["quote"]}"', 'các sổ đã đọc ghi khác', 'Thư hay sổ đúng? Nhờ gửi chứng từ gốc của các giao dịch này.')
    known = {t for s in charged.values() for t in s} | set(txns)
    lost = sorted({ref for _, _, ref in complaint.notices if ref} - known) if known else []
    if lost:
        ask('REFERENCE', CUSTOMER, f'thông báo ghi mã {", ".join(lost)}', 'không nguồn nào có mã này', f'Nhờ gửi lại ảnh thông báo có mã {", ".join(lost)}, thấy đủ mã, giờ và số tiền.')
    if verdict == 'REVERSED' and result['net_vnd'] < complaint.amount_vnd:
        charged_vnd = result['charged_times'] * complaint.amount_vnd
        ask('REFUND', mei.SOURCES['REVERSALS'].provider, f'đã thu {_money(charged_vnd)}', f'{_source("REVERSALS")} ghi hoàn {_money(result["returned_vnd"])}',
            f'Vì sao hoàn nhiều hơn khoản thu thừa cho {", ".join(txns)}? Có dòng hoàn nào bị ghi trùng không?')
    if last:
        if last.get('unsure'):
            ask('SELF', CUSTOMER, 'khách nói một khoản', 'khách cũng nói hai khoản', 'Khách cần trả một hay hai hóa đơn? Nhờ gửi mã đơn hoặc mã hóa đơn của từng khoản.')
        if len({c['says'] for c in claims if c.get('says')}) > 1:
            ask('CHANGED', CUSTOMER, 'lời khách lần trước', 'lời khách lần này', 'Hai lần khách nói khác nhau về số khoản phải trả. Lần nào đúng, và có mã đơn không?')
        if says == 'ONE' and verdict == 'TWO_OBLIGATIONS':
            names = ', '.join(sorted(set(result['duties'].values())))
            ask('WORDS', CUSTOMER, 'khách nói chỉ có một khoản', f'nguồn đã đọc ghi hai: {names}', f'Khách có nhận ra cả hai khoản {names} không? Có ai khác dùng tài khoản này không?')
        if says == 'TWO' and verdict == 'DOUBLE_CHARGE':
            ask('WORDS', CUSTOMER, 'khách nói trả hai khoản', 'nguồn đã đọc ghi cùng một khoản', 'Nhờ khách gửi mã đơn hoặc mã hóa đơn của khoản thứ hai.')
        if says == 'TWO' and verdict == 'NOTICE_REPEATED':
            ask('WORDS', CUSTOMER, 'khách nói trả hai khoản', 'nguồn đã đọc chỉ có một lần thu', 'Khoản thứ hai là đơn nào? Nhờ gửi thông báo có mã giao dịch của cả hai lần.')
        if last.get('amount_vnd') and last['amount_vnd'] != complaint.amount_vnd:
            ask('AMOUNT', CUSTOMER, f'khách nói {_money(last["amount_vnd"])}', f'khiếu nại ghi {_money(complaint.amount_vnd)}', 'Số tiền trên từng thông báo là bao nhiêu? Có phải khách đang nói về giao dịch khác không?')
        if last.get('refunded') is True and result['returned_vnd'] == 0 and verdict != 'NOTICE_REPEATED':
            ask('REFUND', mei.SOURCES['REVERSALS'].provider, 'khách nói đã được hoàn', f'{_source("REVERSALS")} không có khoản nào', f'Có khoản hoàn nào cho {", ".join(txns)} đang xử lý hoặc hoàn ngoài hệ thống không?')
        if last.get('refunded') is False and result['returned_vnd']:
            ask('REFUND', CUSTOMER, 'khách nói chưa được hoàn', f'{_source("REVERSALS")} ghi đã hoàn {_money(result["returned_vnd"])}', f'Nhờ khách xem lại sao kê có khoản cộng {_money(result["returned_vnd"])} không.')
    if any(not r['matches'] for r in receipts):
        ask('RECEIPT', CUSTOMER, 'biên nhận đã gửi', 'không khớp số tiền hoặc thời điểm của khiếu nại', 'Nhờ gửi đúng biên nhận của hai thông báo đang khiếu nại.')
    return found
