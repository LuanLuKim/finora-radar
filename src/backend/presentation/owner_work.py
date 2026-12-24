"""Per-order view of what the accountant has done, for the owner. Read-only."""
from datetime import datetime

from backend.resolution import daily_work

from .owner_position import _open_impacts
from .plain import cause_name

ACTIONS = {
    'proposal_validated': 'Đã lập phương án xử lý',
    'progress_reported': 'Đã cập nhật tiến độ',
    'HumanDispositionRecorded': 'Đã xác minh hồ sơ',
    'handoff_recorded': 'Đã bàn giao',
    'book_adjustment_authorized': 'Đã duyệt điều chỉnh sổ',
    'approval_assignment_changed': 'Đã đổi người ký',
}
DECISIONS = {'approve': 'Đã ký duyệt', 'reject': 'Đã trả lại hồ sơ'}


def work_log(api, bindings, queues, closed, outcomes, reviews, accountants=()):
    """One row per open order and money kind, plus verified cases. Only named accountants count as work."""
    store = api.workflow.store
    rows = []
    for entry, ctx, release in bindings:
        mid = entry['id']
        ordered = {record.key: at.date().isoformat() for record in ctx.snapshot.records('sales_orders')
                   if record.merchant_id == mid and (at := record.get('order_time'))}
        names = {}

        def accountant(actor):
            if actor not in names:
                try:
                    person = api.principal(actor)
                except PermissionError:
                    names[actor] = None
                else:
                    names[actor] = person.name if person.roles.get(mid) == 'accountant' else None
            return names[actor]

        # The first listed accountant with access to the store is the one in charge of it.
        in_charge = next((name for actor in accountants if (name := accountant(actor))), None)
        latest = {}

        def note(key, at, by, action):
            when = datetime.fromisoformat(at)
            # Audit rows arrive in write order, so the later of two equal timestamps wins.
            if key not in latest or when >= latest[key][0]:
                latest[key] = when, dict(last_at=at, last_by=by, last_action=action)

        for log in store.audit_trail(mid):
            action = (DECISIONS.get(log['detail'].get('decision')) if log['action'] == 'approval_recorded'
                      else ACTIONS.get(log['action']))
            if action and (by := accountant(log['actor'])):
                note(log['subject_ref'], log['at'], by, action)
        for item in store.list('Z6', daily_work.KIND, mid):
            data = item['payload']
            if item['key'] != daily_work.SHIFT and data.get('at'):
                note(item['key'], data['at'], data['author_name'], f"Đã giao cho {data['recipient_name']}")

        cases = {row['case_ref']['case_key']: row for row in (*queues.get(mid, ()), *closed.get(mid, ()))}
        amounts, titles = {}, {}
        for order, finding, _, kind, amount in _open_impacts(release, outcomes):
            if kind == 'transit':
                continue
            key = order.order_id, kind
            amounts[key] = amounts.get(key, 0) + amount
            titles.setdefault(key, (finding.code, cause_name(finding.code, ctx.policy.root_causes)))

        def add(order_id, kind, cause, title, amount, state):
            case = cases.get(order_id, {})
            done = latest.get(order_id, (None, {}))[1]
            rows.append(dict(
                merchant_id=mid, order_id=order_id, kind=kind, cause=cause, title=title, amount_vnd=amount,
                ordered_on=ordered.get(order_id), status=case.get('status'), assignee=case.get('assignee'),
                accountant=in_charge,
                deadline=case.get('deadline'), state=state or ('working' if done else 'untouched'),
                **dict(dict(last_at=None, last_by=None, last_action=None), **done)))

        for (order_id, kind), amount in amounts.items():
            add(order_id, kind, *titles[order_id, kind], amount,
                'waiting_owner' if (mid, order_id) in reviews else None)
        seen = {order_id for order_id, _ in amounts}
        for row in closed.get(mid, ()):
            order_id, amount = row['case_ref']['case_key'], (row.get('outcome') or {}).get('amount_vnd')
            if order_id in ordered and order_id not in seen:
                add(order_id, None, None, 'Đã xác minh kết quả', amount, 'done')
    order = dict(waiting_owner=0, untouched=1, working=2, done=3)
    rows.sort(key=lambda row: (order[row['state']], -(row['amount_vnd'] or 0), row['merchant_id'], row['order_id']))
    return rows
