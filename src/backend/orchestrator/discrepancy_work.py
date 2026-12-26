"""Internal handovers for Z8 cases. Z6 resolution keys cannot identify these cases."""
from datetime import datetime

from backend.governance.authz import require
from backend.investigation.discrepancy_next import next_sources
from backend.shared_state.errors import VersionConflict

PUBLICATION = 'discrepancy_publication'
FIELDS = {'recipient', 'reviewer', 'due_at', 'note', 'version_no'}


def visible(row, principal, mid):
    if principal is None:  # trusted internal calls
        return True
    role = require(principal, mid, 'investigate')
    team = row.get('assignment')
    return not team or role == 'owner' or principal.account_id in (team['recipient'], team['reviewer'])


def assign(rows, change, data, state, independent):
    current = rows[-1]['summary']
    if (data.keys() != FIELDS or type(data['version_no']) is not int
            or any(not isinstance(data[k], str) or not data[k].strip() for k in ('recipient','reviewer','note'))
            or not isinstance(data['due_at'], str) or datetime.fromisoformat(data['due_at']).tzinfo is None
            or len(data['note']) > 500 or data['recipient'] == data['reviewer']):
        raise ValueError('Cần người nhận, người soát độc lập, lý do và hạn nội bộ.')
    if data['version_no'] != current['version_no']:
        raise VersionConflict('Phiên bản đã thay đổi.')
    for field, permission in [('recipient', 'investigate'), ('reviewer', 'approve_1')]:
        person = state['people'][field]
        if person.account_id != data[field] or not person.explicit:
            raise PermissionError('Cần tài khoản có tên.')
        require(person, state['ctx'].merchant_id, permission)
    independent(rows, data['reviewer'])
    change['assignment'] = dict(data, actor=change['actor'], at=change['at'])
    change['summary'] = dict(current, assignment=change['assignment'])
    return True


def work(row, now):
    assignment = row.get('assignment', {})
    result = row['result']
    partner = row.get('publication', {}).get('due_at')
    internal = assignment.get('due_at')
    due = min((t for t in (partner, internal) if t), key=datetime.fromisoformat, default=None)
    overdue = bool(due and datetime.fromisoformat(now) >= datetime.fromisoformat(due))
    route = row.get('route')
    job = dict(recipient=assignment.get('recipient'), group='accounting', reviewer=assignment.get('reviewer'),
               first_seen=row.get('first_seen', row['case']['as_of']), partner_due=partner,
               internal_due=internal, due_at=due, overdue=overdue, posted=False, sent=False)
    if result is None:
        return dict(job, action=route, stop_reason='missing_source', question=None,
                    open_vnd=None, paid_later_vnd=None)
    plan = next_sources(result, {}, budget=10)
    if row.get('publication',{}).get('reason') in ('possible_duplicate','order_conflict'):
        action = 'investigate'
        plan.update(stop_reason='HUMAN_REVIEW', question='Đối tác có thể xác nhận mã đơn, mã giao dịch và lệnh chuyển gốc không?')
    elif row['status'] == 'APPROVED':
        action = 'verify_outcome'
    elif route in ('review_change', 'quarantine', 'matched', 'wait', 'missing_source'):
        action = route
    elif row['status'] in ('REOPENED', 'REJECTED'):
        action = 'reassess'
    elif result['status'] == 'EXPLAINED':
        action = 'review'
    else:
        action = 'investigate'
    return dict(job, action=action, stop_reason=plan['stop_reason'], question=plan['question'],
                open_vnd=result['unexplained_vnd'], paid_later_vnd=result['paid_later_vnd'])


def priority(row):
    job = row['work']
    amount = job['open_vnd']
    return (row['status'] not in ('REOPENED', 'CONFLICT'), not job['overdue'],
            amount is None, -abs(amount) if amount is not None else None, datetime.fromisoformat(job['first_seen']))
