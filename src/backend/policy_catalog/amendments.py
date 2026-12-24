"""Match approved local addenda and compare their structured terms. Never infer terms from prose."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from backend.common.calendar import BusinessCalendar


EVENTS = {'settlement_date': 'ngày lập bảng kê', 'delivered_at': 'ngày giao khách',
          'expected_payout_date': 'ngày dự kiến chuyển tiền', 'due_with_grace': 'ngày hết ân hạn'}
_BASIS = {'delivery': 'giờ giao khách', 'handover': 'giờ bàn giao cho hãng'}


def _approved(item: dict, merchant: str, contract: dict, code: str) -> bool:
    if (not isinstance(item, dict) or item.get('merchant_id') != merchant or item.get('status') != 'approved'
            or item.get('source_kind', 'private_contract') != 'private_contract'
            or item.get('contract_id') != contract['contract_id'] or item.get('code') != code):
        return False
    if any(item.get(k, contract[k]) != contract[k] for k in ('provider_code', 'method_code', 'rail_code')):
        return False
    if any(not isinstance(item.get(k), str) or not item[k].strip()
           for k in ('agreement_id', 'reference', 'document', 'excerpt')):
        return False
    if type(item.get('version')) is not int or item['version'] <= 0:
        return False
    if (not isinstance(item.get('contact', ''), str) or not isinstance(item.get('evidence', []), list)
            or not all(isinstance(doc, str) for doc in item.get('evidence', []))
            or item.get('penalty_basis') not in (None, 'delivery', 'handover')):
        return False
    try:
        approved = datetime.fromisoformat(item['approved_at'])
        start = date.fromisoformat(item['effective_from'])
        end = date.fromisoformat(item['effective_to']) if item.get('effective_to') is not None else date.max
    except (ValueError, TypeError, KeyError):
        return False
    return approved.tzinfo is not None and start <= end


def _source(item: dict) -> dict:
    end = item.get('effective_to') or 'chưa ấn định'
    return dict(document=item['document'], reference=item['reference'], version=str(item['version']),
                locator=item['agreement_id'], excerpt=item['excerpt'], approved_at=item['approved_at'],
                effective_from=item['effective_from'], effective_to=item.get('effective_to'),
                validity=f"Từ {item['effective_from']} đến {end}")


def _rule(item: dict) -> tuple | None:
    event, days, kind = item.get('deadline_event'), item.get('deadline_days'), item.get('day_type')
    if isinstance(event, str) and event in EVENTS and type(days) is int and 0 <= days <= 3650 and kind in (
            'business', 'calendar'):
        return event, days, kind
    return None


def _duration(rule: tuple) -> str:
    event, days, kind = rule
    unit = 'ngày làm việc' if kind == 'business' else 'ngày theo lịch'
    return f'{days} {unit} từ {EVENTS[event]}'


def _compare(current: dict, previous: dict) -> dict | None:
    changes = []
    for label, before, after in (
            ('Mốc tính phạt', _BASIS.get(previous.get('penalty_basis')), _BASIS.get(current.get('penalty_basis'))),
            ('Hạn', _duration(_rule(previous)) if _rule(previous) else None,
             _duration(_rule(current)) if _rule(current) else None),
            ('Đầu mối', previous.get('contact'), current.get('contact')),
            ('Chứng từ', ', '.join(previous.get('evidence') or []), ', '.join(current.get('evidence') or []))):
        if before != after:
            changes.append(f"{label} từ {before or 'chưa có'} sang {after or 'chưa có'}")
    if not changes:
        return None
    return dict(title='Thay đổi phụ lục áp dụng', previous=_source(previous), current=_source(current),
                differences=changes, impact='Kiểm tra lại hồ sơ theo phụ lục đúng kỳ trước khi gửi.')


def _deadline(path: dict, rules: set[tuple], events: dict, calendar: BusinessCalendar, as_of: date) -> None:
    if len(rules) > 1:
        path.update(deadline_status='conflict', deadline_answer='Các phụ lục quy định hạn khác nhau.',
                    deadline_missing='Xác nhận điều khoản ưu tiên và cách đếm hạn')
        return
    if not rules:
        return
    rule, = rules
    event, days, kind = rule
    start, sources = events.get(event, (None, []))
    if start is None:
        path.update(deadline_start_missing=True, deadline_status='insufficient', deadline_state='unknown',
                    deadline_answer=f'Quy định {_duration(rule)}. Chưa xác định được ngày bắt đầu.',
                    deadline_missing=f'Chứng từ xác nhận {EVENTS[event]} cho đúng giao dịch')
        return
    end = calendar.add_business_days(start, days) if kind == 'business' else start + timedelta(days=days)
    state = 'past' if as_of > end else 'open'
    notice = 'Đã qua hạn tại ngày chốt.' if state == 'past' else 'Chưa qua hạn tại ngày chốt.'
    path.update(deadline=end.isoformat(), deadline_state=state, deadline_status='resolved', deadline_missing=None,
                deadline_sources=[*path['sources'], *sources],
                deadline_answer=f'Hạn đến hết {end:%d/%m/%Y} (UTC+7). Tính {_duration(rule)} '
                                f'({start:%d/%m/%Y}), ngày bắt đầu là ngày 0. {notice}')


def apply_amendments(path: dict, amendments, merchant: str, contract: dict, events: dict,
                     calendar: BusinessCalendar, as_of: date) -> list[dict]:
    """Apply only structured clauses, and only to the question each actually settles."""
    when = date.fromisoformat(contract['transaction_date'])
    history = [item for item in amendments if _approved(item, merchant, contract, path['code'])]
    active = sorted((item for item in history if date.fromisoformat(item['effective_from']) <= when and
                     (not item.get('effective_to') or when <= date.fromisoformat(item['effective_to']))),
                    key=lambda item: (item['agreement_id'], item['version']))
    if not active:
        if history:
            ended = any(item.get('effective_to') and date.fromisoformat(item['effective_to']) < when for item in history)
            path['agreement_lookup'] = 'expired' if ended else 'not_effective'
        return []
    path.update(agreement_ids=[a['agreement_id'] for a in active], agreement_status='resolved', agreement_lookup='resolved',
                sources=[_source(a) for a in active])
    contacts = {a['contact'] for a in active if a.get('contact')}
    if len(contacts) == 1:
        path['contact'] = next(iter(contacts))
    if len(contacts) > 1:
        path.update(agreement_status='conflict', agreement_lookup='conflict', contact='Người phụ trách hợp đồng')
        path['missing'].append('Xác nhận đầu mối tiếp nhận do phụ lục chỉ định khác nhau')
    path['agreement_evidence'] = list(dict.fromkeys(doc for a in active for doc in a.get('evidence', [])))
    path['evidence'] = list(dict.fromkeys([*path['evidence'], *path['agreement_evidence']]))
    if path['deadline_status'] == 'not_applicable':
        return []
    if path['code'] == 'PAYOUT_NETTING':
        bases = {a['penalty_basis'] for a in active if a.get('penalty_basis') in _BASIS}
        if len(bases) > 1:
            path.update(right_status='conflict', right='Các phụ lục nêu mốc tính phạt khác nhau.',
                        right_missing=['Xác nhận phụ lục ưu tiên giữa mốc giao khách và mốc bàn giao'])
        elif bases == {'handover'}:
            gap = 'Biên bản có giờ bàn giao cho hãng và mốc bàn giao đã cam kết'
            path.update(penalty_basis='handover', right='Phụ lục dùng giờ bàn giao cho hãng. '
                        'Giờ giao khách không xác nhận được mốc này.', right_missing=[gap],
                        next_step='Xin biên bản bàn giao cho hãng và mốc bàn giao đã cam kết để kiểm tra khoản phạt.')
            path['evidence'].append(gap)
        elif bases == {'delivery'}:
            path.update(penalty_basis='delivery', right_title='Mốc xét phạt',
                        right='Phụ lục dùng giờ giao khách. Cần kiểm tra thêm mức phạt và các ngoại lệ.',
                        right_missing=[], right_status='resolved',
                        next_step='Đối chiếu giờ giao khách với cam kết, kiểm tra mức phạt và ngoại lệ trên phụ lục.')
    elif contacts and len(contacts) == 1:
        path.update(right='Phụ lục nêu đầu mối tiếp nhận. Riêng điều này chưa xác nhận quyền được thanh toán.',
                    right_missing=['Điều kiện và ngoại lệ để được thanh toán'])
    _deadline(path, {rule for a in active if (rule := _rule(a))}, events, calendar, as_of)
    if 'conflict' in (path['deadline_status'], path['right_status'], path['agreement_status']):
        path.update(agreement_status='conflict', agreement_lookup='conflict', next_step='Nhờ người phụ trách hợp đồng xác nhận phụ lục ưu tiên.')
    elif path['deadline_state'] == 'past':
        path['next_step'] = 'Hạn đã qua. Xác minh với đầu mối về ngoại lệ trước khi gửi. ' + path['next_step']
    if len(active) != 1:
        return []
    # Compare only a unique predecessor for this merchant, contract and cause.
    previous = [a for a in history if a.get('effective_to') and a['effective_to'] < active[0]['effective_from']]
    if not previous:
        return []
    end = max(a['effective_to'] for a in previous)
    nearest = [a for a in previous if a['effective_to'] == end]
    if len(nearest) == 1 and (change := _compare(active[0], nearest[0])):
        return [change]
    return []
