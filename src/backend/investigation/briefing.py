"""The standing part of the investigator's instructions: this shop's lessons, the ways of working its accountant agreed
with, the terms in force and the known kind of gap.

It is loaded for every investigation, so experience and policy never depend on the model asking for them.
"""
from __future__ import annotations

import json

TERMS = ('provider_code', 'method_code', 'rail_code', 'percent_bps', 'fixed_fee_vnd', 'commission_bps', 'payment_fee_bps',
         'withholding_bps', 'sla_business_days', 'cutoff_hour', 'effective_from', 'effective_to')
KIND = ('responsible_party', 'evidence_on_file', 'evidence_checklist', 'preconditions', 'prohibitions', 'deadline')
ON_FILE = ('`evidence_on_file` đã có trong chứng từ ghi bên cạnh. Giá trị có thể được giữ kín và hệ thống tự điền vào '
           'đề nghị. Không đề nghị ai cung cấp các mục này.')
MAX_CODES, MAX_CONTRACTS = 3, 3
SHAPES = {'one_credit_many_orders': 'một báo có trả nhiều đơn', 'many_credits_one_order': 'nhiều báo có trả một đơn',
          'one_to_one': 'một báo có trả một đơn', 'many_to_many': 'nhiều báo có trả nhiều đơn',
          'none': 'không đề xuất ghép tiền'}
CLUES = {'order_code': 'vài số của mã đơn nằm trong nội dung chuyển khoản', 'goods': 'tên hàng trong nội dung chuyển khoản trùng hàng của đơn',
         'buyer_name': 'nội dung chuyển khoản nhắc người mua của đơn', 'order_note': 'ghi chú của đơn', 'ticket': 'phiếu hỗ trợ của đơn',
         'near_code': 'mã đơn gõ sai hoặc bị cắt, gần đúng với đơn', 'clock': 'giờ tạo hóa đơn so với giờ tiền về'}


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def briefing(tools) -> str:
    """Text for the end of the system prompt. Reading a term here also makes it citable, like a tool read."""
    scope = tools.scope
    parts = []
    lines, more = tools.shop_memory()
    if lines:
        rows = [f"- {' '.join(row['statement'].split())} · id {', '.join(row['ids'])}" + (
            f" · đúng ở {row['confirmed_uses']} hồ sơ kế toán đã duyệt" if row['confirmed_uses'] else '') for row in lines]
        if more:
            rows.append(f'- Còn {more} bài học chưa nạp. Dùng `search_knowledge` khi các dòng trên không giải thích được dấu hiệu.')
        parts.append('### Kinh nghiệm của cửa hàng, kế toán đã xác nhận\n' + '\n'.join(rows))
    rows = [f"- {way['code']}, {SHAPES[way['shape']]}: kế toán đồng ý {way['right']}/{way['right'] + way['wrong']} hồ sơ. "
            f"Dấu hiệu đã dùng: {', '.join(CLUES.get(name, name) for name in way['reads'])}." for way in tools.knowledge.ways()]
    if rows:
        parts.append('### Cách làm kế toán đã xác nhận đúng, thử trước\n' + '\n'.join(rows) + '\nTìm các dấu hiệu này trước. '
                     'Đơn đang mở phải có chứng từ của chính nó. Không khớp thì đổi cách, không ép theo kết quả cũ.')
    contracts = sorted({order.expected.contract_id for order in scope.orders if order.expected.contract_id})[:MAX_CONTRACTS]
    rows = [f'- {ref}: ' + _json({name: row[name] for name in TERMS if row.get(name) not in (None, 0)})
            for key in contracts for ref, row in tools.read_contract(key).items()]
    if rows:
        parts.append('### Điều khoản đang áp dụng cho đơn này\n' + '\n'.join(rows))
    rows = []
    for code in scope.codes[:MAX_CODES]:
        for row in tools.read_playbook(code).values():
            guide = {name: row['playbook'][name] for name in KIND if (row.get('playbook') or {}).get(name)}
            if guide:
                rows.append(f"- {code}: {(row.get('taxonomy') or {}).get('name_vi') or ''} {_json(guide)}")
    if rows:
        if any('"evidence_on_file"' in row for row in rows):
            rows.append(ON_FILE)
        parts.append('### Cách điều tra loại chênh lệch này\n' + '\n'.join(rows))
    return '\n\n## Briefing for this case\n' + '\n\n'.join(parts) + '\n' if parts else ''
