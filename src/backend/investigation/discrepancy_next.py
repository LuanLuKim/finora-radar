"""Read-only evidence planning for the remaining discrepancy. Costs are simulated."""
from collections.abc import Mapping
from datetime import datetime

from backend.common.discrepancy import CAUSES
from backend.investigation.evidence_planner import Document, rank_next

# A source can distinguish these outcomes from each other and from an unrelated cause.
# A partner payout statement does not replace the detailed adjustment schedule.
SOURCES = {
    'PARTNER_ADJUSTMENTS': ('Bảng điều chỉnh của đối tác', 'Đối tác', 1,
                            ('ADJUSTMENT', 'VOUCHER', 'FEE', 'NOT_DUE', 'PARTNER_OWES')),
    'REFUND_LEDGER': ('Sổ hoàn tiền', 'Đối tác', 1, ('REFUND',)),
    'BANK': ('Sao kê ngân hàng', 'Ngân hàng', 2, ('PARTNER_OWES', 'REFUND')),
    'BOOKS': ('Sổ hạch toán', 'Kế toán', 2, ('MISSING_ENTRY',)),
    'COD_STATEMENT': ('Bảng nộp tiền thu hộ', 'Đơn vị vận chuyển', 2, ('COD_NOT_REMITTED',)),
}
STOP = {
    'ENOUGH_EVIDENCE': 'Đã giải thích đủ.',
    'HUMAN_REVIEW': 'Cần người kiểm tra trước khi tiếp tục.',
    'BUDGET_EXHAUSTED': 'Không đủ ngân sách đọc thêm chứng từ.',
    'UNKNOWN_NO_USEFUL_SOURCE': 'Không còn nguồn hữu ích sẵn sàng để đọc.',
    'SURPLUS': 'Đã nhận thừa, cần đối chiếu khoản trả bù.',
}


def money(value):
    return f'{value:,}'.replace(',', '.') + ' đồng'


def _choose(plan, strategy, order, reliability):
    """Rank only permitted, useful sources. Historical counts affect ordering alone."""
    if strategy not in ('fixed', 'cheapest', 'value'):
        raise ValueError('Unknown ordering')
    if not plan['next']:
        return
    positions = {k: i for i, k in enumerate(order or SOURCES)}
    for row in plan['ranking']:
        key = row['evidence_id']
        if reliability:
            good, total = reliability.get(key, (0, 0))
            if not 0 <= good <= total:
                raise ValueError('Invalid source counts')
            row['availability'] = (good + 1) / (total + 2)
            row['score'] *= row['availability']

    def priority(row):
        position = positions.get(row['evidence_id'], len(positions))
        score = {'fixed': position, 'cheapest': row['cost_units'], 'value': -row['score']}[strategy]
        return not row['mandatory'], score, position

    options = sorted(plan['ranking'], key=priority)
    plan['ranking'] = options
    pick = next((r for r in options if r['cost_units'] <= plan['budget_left']
                 and (not plan['missing_mandatory'] or r['mandatory'])), None)
    if not pick:
        plan.update(next=None, stop_reason='BUDGET_EXHAUSTED')
        return
    why = {'fixed': 'Thứ tự cố định', 'cheapest': 'Chi phí thấp nhất',
           'value': f"Phân biệt được {pick['pairs_separated']} cặp giả thuyết"}[strategy]
    if pick['mandatory']:
        why = 'Chứng từ bắt buộc'
    plan['next'] = dict(pick, reason=f"{why}, chi phí {pick['cost_units']} đơn vị mô phỏng")


def next_sources(result: dict, unready: Mapping[str, str], budget: int, *, allowed=None, mandatory=(),
                 now=None, available_at=None, revisions=None, read_versions=None, strategy='value',
                 order=None, reliability=None) -> dict:
    seen = set(result.get('seen', ()))
    for line in result['by_cause'] + result.get('payments', []):
        seen.add(line['source'])
        if line['source'] == 'PARTNER_STATEMENT' and line['cause'] == 'ADJUSTMENT':
            seen.add('PARTNER_ADJUSTMENTS')
    for key, revision in (revisions or {}).items():
        if (read_versions or {}).get(key) == revision:
            seen.add(key)
        else:
            seen.discard(key)
    unready = dict(unready)
    if available_at:
        for key, when in available_at.items():
            if datetime.fromisoformat(when) > datetime.fromisoformat(now):
                unready[key] = when
    hypotheses = CAUSES.keys() - set(result.get('excluded_causes', ()))
    waiting, available = [], []
    for source, (title, owner, cost, outcomes) in SOURCES.items():
        if allowed is not None and source not in allowed:
            available.append(Document(source, source, cost, {}, permitted=False))
            continue
        if source in unready:
            waiting.append(dict(source=source, title=title, owner=owner, until=unready[source]))
            continue
        separates = {h: h if h in outcomes else 'OTHER' for h in hypotheses}
        available.append(Document(source, source, cost, separates, title=title, mandatory=source in mandatory))

    plan = rank_next(hypotheses, available, seen, budget)
    _choose(plan, strategy, order, reliability)
    plan.update(seen=sorted(seen), waiting=waiting, question=None)
    reason = None
    if result['conflicts'] or result['disputed'] or result['waiting_for']:
        reason = 'HUMAN_REVIEW'
        for clash in result.get('conflict_details', []):
            if not clash['difference_vnd']:
                continue
            amount = clash['difference_vnd']
            records = clash['records']
            owner = 'Đối tác' if any(r['source'] == 'PARTNER_STATEMENT' for r in records) else (
                'Ngân hàng' if all(r['source'] == 'BANK' for r in records) else 'Kế toán')
            refs = ', '.join(r['line_id'] for r in records)
            plan['question'] = dict(owner=owner, amount_vnd=amount,
                                    text=f'Các dòng {refs} chênh {money(amount)}. Xin xác nhận số tiền đúng?')
            break
    elif result['status'] == 'SURPLUS':
        reason = 'SURPLUS'
    elif set(mandatory) - seen and not plan['missing_mandatory'] and not result['unexplained_vnd']:
        reason = 'HUMAN_REVIEW'
    elif not result['unexplained_vnd'] and not plan['missing_mandatory']:
        reason = 'ENOUGH_EVIDENCE'
    if reason:
        plan.update(next=None, ranking=[], stop_reason=reason)
    elif pick := plan['next']:
        owner = SOURCES[pick['evidence_id']][1]
        amount = result['unexplained_vnd']
        plan['question'] = dict(owner=owner, amount_vnd=amount,
                                text=f"Xin cung cấp {pick['title']} để làm rõ phần chênh {money(amount)}?")
    elif plan['stop_reason'] == 'ENOUGH_EVIDENCE':
        plan['stop_reason'] = 'UNKNOWN_NO_USEFUL_SOURCE'
    plan['stop'] = plan['stop_reason'] is not None
    return plan


def handoff(file: dict, **planning) -> dict:
    """Render a single case snapshot. All displayed amounts come from settle."""
    result = file['result']
    documents = {d['doc_id']: d for d in file['documents']}
    latest = {d['doc_key']: d for d in file['documents']}
    seen = {d['doc_type'] for d in latest.values()}
    if file['engine_release_id']:
        seen.add('ENGINE')
    unready = {}
    skipped = []
    for lead in file['open_leads']:
        document = documents.get(lead.get('doc_id'))
        if not document:
            skipped.append(f"Đối soát tự động, {lead.get('order_id', '')} ({lead['reason']})")
            continue
        skipped.append(f"{document['doc_key']}, dòng {lead['row']} ({lead['reason']})")
        if lead['reason'] == 'UNCONFIRMED':
            source = document['doc_type']
            if source == 'PARTNER_STATEMENT' and lead['fields']['line_type'] == 'adjustment':
                source = 'PARTNER_ADJUSTMENTS'
            if source == 'PARTNER_STATEMENT' and lead['fields']['line_type'] == 'refund':
                source = 'REFUND_LEDGER'
            unready[source] = lead['fields']['status']
    excluded = ['FEE'] if file['case']['basis'] == 'net' else []
    plan = next_sources(dict(result, seen=seen, excluded_causes=excluded), unready, budget=10, **planning)

    packet = file.get('publication') or {}
    hold = packet.get('reason') in ('possible_duplicate', 'order_conflict')
    if hold:
        # A zero monetary gap does not resolve competing identifiers.
        plan.update(stop=True, stop_reason='HUMAN_REVIEW', next=None, ranking=[],
                    question=dict(owner='Đối tác', text=file['work']['question']))

    def label(key):
        d = documents.get(key)
        return f"{d['doc_key']} (bản {d['version_no']})" if d else key

    cid = file['case_id']
    lines = [f"# Hồ sơ {file['case']['external_case_id']} ({cid}), bản {file['version_no']}",
             'Bảng AUTHORITY dùng tạm, chưa có kế toán xác nhận.',
             f"Chênh lệch {money(result['gap_vnd'])}. Đã giải thích {money(result['explained_vnd'])}.",
             f"Trả thừa {money(result['surplus_vnd'])}." if result.get('surplus_vnd') else
             f"Còn chênh {money(result['unexplained_vnd'])}.",
             '', '## Phân rã và căn cứ', 'Khoản | Đơn | Số tiền | Dòng | Chứng từ', '---|---|---:|---|---']
    for row in result['by_cause'] + result.get('payments', []):
        refs = [label(k) for k in row['document_ids']] + row['evidence_ids']
        ids = row.get('line_ids', [row['covers']])
        lines.append(' | '.join([row['title'], row['order_id'], money(row['amount_vnd']),
                                 ', '.join(ids), ', '.join(refs)]))
    if packet:
        key = packet['key']
        lines += ['', f"## Lô {key['business_id']} · kỳ {key['origin_period']} · bản {packet['revision']}"]
        for source in packet['evidence']:
            lines.append(f"- {source['source_id']} · dòng {source['row_id']} · bản {source['revision']}")
        if hold:
            lines.append('Chưa xác nhận liên kết đơn hàng.' if packet['reason'] == 'order_conflict'
                         else 'Có dấu hiệu nhận trùng, cần kiểm tra lệnh chuyển gốc.')
        explanations = {
            'missing_charge_id': 'Thiếu mã giao dịch trên dòng bán. Xin bảng kê chi tiết.',
            'payment_identity': 'Chưa tìm được đúng một giao dịch. Kiểm tra sổ cổng thanh toán và đơn gốc.',
            'payment_status': 'Trạng thái giao dịch chưa xác nhận thu tiền. Xin bằng chứng thu của cổng.',
            'payment_time': 'Thiếu thời điểm thanh toán. Xin nhật ký giao dịch.',
            'order_conflict': 'Chưa xác định được đơn duy nhất. Đối chiếu sổ bán hàng với mã đơn của đối tác.',
        }
        for lead in packet['alternatives']:
            if lead.get('row_id'):
                lines.append(f"- Cần kiểm tra dòng {lead['row_id']}.")
                lines.extend(f"  - {explanations[c]}" for c in lead.get('checks', ()) if c in explanations)
                lines.extend(f"  - Giao dịch cần kiểm tra · {pid}" for pid in lead.get('payment_ids', ()))
    lines += ['', '## Tranh chấp và xung đột']
    if not (result['disputed'] or result['conflicts'] or result['waiting_for']):
        lines.append('Không có.')
    for e in file['events']:
        if e['event_id'] in result['disputed']:
            lines.append(f"- Phản bác của {e['actor']} về {label(e['doc_id']) or e['refers']}. Xem ghi chú trong sự kiện {e['event_id']}.")
    for key in result['waiting_for']:
        lines.append(f'- Chờ căn cứ gốc {key}.')
    lines.extend(f'- Xung đột {reason}' for reason in result['conflicts'])
    for clash in result.get('conflict_details', []):
        for r in clash['records']:
            ref = label(r['document_id']) or ', '.join(r['evidence_ids'])
            lines.append(f"- {ref}, dòng {r['line_id']}, đơn {r['order_id']}, {money(r['amount_vnd'])}.")
    lines += ['', '## Nguồn đã xem và bỏ qua',
              'Đã xem ' + ', '.join(sorted(seen) + sorted(latest)),
              'Bỏ qua ' + (', '.join(skipped) or 'không có dòng nào.')]
    for item in plan['waiting']:
        lines.append(f"Cần chờ {item['owner']} cung cấp {item['title']} ({item['until']}).")
    lines += ['', '## Thay đổi so với bản trước']
    versions = file['versions']
    now = set(result['active'])
    past = {eid for v in versions[:-1] for eid in v['result']['active']}
    prior = set(versions[-2]['result']['active']) if len(versions) > 1 else set()
    removed = set()
    changes = []
    lost, changed = past - now, prior ^ now
    for event in file['events']:
        eid = event['event_id']
        if eid in lost and event['covers']:
            removed.add(event['covers'])
        if eid in changed:
            action = 'Thêm' if eid in now else 'Đã rút' if eid in result['withdrawn'] else 'Bỏ căn cứ'
            title = CAUSES.get(event['cause'], 'Tiền trả bù')
            changes.append(f"- {action} {title}, dòng {event['covers']}, {label(event['doc_id']) or event['source']}.")
    lines += changes or ['Không đổi căn cứ tính tiền.']
    lines += ['', '## Bước tiếp theo']
    if plan['stop']:
        lines.append(STOP[plan['stop_reason']])
    if question := plan['question']:
        lines.append(f"Bản nháp chưa gửi cho {question['owner']}. {question['text']}")
    return dict(case_id=cid, file_name=f'ho-so-{cid}.md', text='\n'.join(lines) + '\n',
                plan=plan, removed_line_ids=sorted(removed))
