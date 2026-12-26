"""Compare processing charges independently of the gross/net settlement explanation."""
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from backend.common import money
from backend.common.canonical import digest
from backend.investigation.discrepancy import settle
from backend.shared_state.errors import VersionConflict

FIELDS = {'orders', 'revision'}


def check(history, data, events):
    """Keep documented charges even on net cases. Reuse settlement's deduplication and withdrawals."""
    basis = next((r['fee_evidence'] for r in reversed(history) if 'fee_evidence' in r), {})
    quotes = {q['order_id']: q for q in basis.get('quotes', [])}
    groups = defaultdict(list)
    blocked = {}
    disputed = {e.doc_id for e in events if e.kind == 'dispute' and e.doc_id}
    # A statement revision can retain claims (and their original IDs) from earlier versions.
    disputed_claims = {claim['event_id'] for row in history if (doc := row.get('document'))
                       and doc['doc_id'] in disputed for claim in doc['claims']}
    if any(e.cause == 'FEE' for e in events):
        result = settle(data['expected_amount'] - data['received_amount'], events)
        for detail in result['conflict_details']:
            for record in detail['records']:
                if record['cause'] == 'FEE':
                    oid = record['order_id']
                    blocked[oid] = 'conflicting_charges'
                    if record['document_id']:
                        groups[oid].append(dict(document_ids=[record['document_id']], line_ids=[record['line_id']]))
        for line in result['by_cause']:
            if line['line_type'] == 'payment_fee' and line['document_ids']:
                groups[line['order_id']].append(line)
                if disputed.intersection(line['document_ids']) or disputed_claims.intersection(line['event_ids']):
                    blocked.setdefault(line['order_id'], 'disputed_charge')

    orders, differences = [], {}
    for oid in sorted(set(data['order_ids'])):
        lines = groups[oid]
        actual = sum(line['amount_vnd'] for line in lines) if lines and oid not in blocked else None
        quote = quotes.get(oid, dict(order_id=oid, reason='missing_order', expected_vnd=None, contract_id=None))
        reason = blocked.get(oid, quote['reason'])
        if actual is None and not reason:
            reason = 'missing_payment_fee'
        diff = None
        if not reason:
            diff = actual - quote['expected_vnd']
            differences[oid] = diff
        orders.append(dict(quote, reason=reason, actual_vnd=actual, difference_vnd=diff,
                           document_ids=sorted({key for line in lines for key in line['document_ids']}),
                           line_ids=sorted({key for line in lines for key in line['line_ids']})))
    return dict(orders=orders, checked=len(differences), unchecked=len(orders) - len(differences),
                signed_vnd=sum(differences.values()) if differences else None,
                absolute_vnd=sum(map(abs, differences.values())) if differences else None,
                differences_vnd={k: v for k, v in differences.items() if v})


def refresh(rows, change, data, state):
    """Re-evaluate the latest order evidence on a fresh release."""
    previous = next((r['fee_evidence'] for r in reversed(rows) if 'fee_evidence' in r), None)
    if previous:
        change['fee_evidence'] = _snapshot(state, previous['orders'], previous['revision'], change['at'])


def attach(rows, change, data, state):
    """Accept a complete revision of order inputs. Prices and policies come from the server."""
    revision, orders = data.get('revision'), data.get('orders')
    if type(revision) is not int or revision <= 0 or not isinstance(orders, list):
        raise ValueError('Cần số bản dương và danh sách đơn.')
    previous = [row['fee_evidence'] for row in rows if 'fee_evidence' in row]
    for item in previous:
        if item['revision'] == revision:
            if digest(item['orders']) != digest(orders):
                raise VersionConflict('Cùng bản đơn hàng nhưng thay đổi nội dung.')
            return False
    if previous and revision < previous[-1]['revision']:
        return False
    wanted = set(rows[-1]['summary']['case']['order_ids'])
    for order in orders:
        _validate(order, wanted)
        wanted.remove(order['order_id'])
    change['fee_evidence'] = _snapshot(state, orders, revision, change['at'])
    return True


def _validate(order, wanted):
    text = {'order_id', 'provider', 'method', 'document_id', 'paid_at'}
    if (not isinstance(order, dict) or order.keys() != text | {'amount_vnd'}
            or any(not isinstance(order[k], str) or not order[k] or order[k].strip() != order[k]
                   or not order[k].isprintable() for k in text)
            or order['order_id'] not in wanted
            or type(order['amount_vnd']) is not int or order['amount_vnd'] <= 0):
        raise ValueError('Đơn trùng, ngoài hồ sơ hoặc dữ liệu thanh toán không hợp lệ.')
    try:
        if datetime.fromisoformat(order['paid_at']).tzinfo is None:
            raise ValueError
    except ValueError:
        raise ValueError('Giờ thanh toán phải có múi giờ.') from None


def dependencies(state):
    # A owns both policy selection and fee arithmetic. The base build lacks processing_fee.
    return (state['fee_policy'] if 'fee_policy' in state else state['ctx'].policy,
            state.get('processing_fee', getattr(money, 'processing_fee', None)))


def _snapshot(state, orders, revision, known_at):
    policy, price = dependencies(state)
    merchant = state['ctx'].merchant_id
    if policy.merchant_id != merchant:
        raise PermissionError('Biểu phí khác cửa hàng.')
    quotes = [_quote(merchant, policy, price, order, known_at) for order in orders]
    evidence = dict(revision=revision, orders=orders, quotes=quotes, known_at=known_at, policy_id=policy.policy_id)
    return dict(evidence, digest=digest(evidence))


def _quote(merchant, policy, price, order, known_at):
    quote = dict(order, contract_id=None, expected_vnd=None, reason=None, policy_id=policy.policy_id)
    if price is None:
        return dict(quote, reason='fee_service_unavailable')
    date = datetime.fromisoformat(order['paid_at']).astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).date()
    resolved = policy.resolve(merchant, order['provider'], order['method'], date, known_at=known_at)
    if resolved.status != 'resolved' or len(resolved.candidates) != 1:
        return dict(quote, reason='conflict' if resolved.status == 'resolved' else resolved.status,
                    candidate_ids=sorted(t.contract_id for t in resolved.candidates))
    term, = resolved.candidates
    quote.update(contract_id=term.contract_id, contract_ref='contracts:' + term.contract_id,
                 received_at=getattr(term, 'received_at', None))
    try:
        value = price(order['amount_vnd'], term.percent_bps, fixed_vnd=term.fixed_fee_vnd,
                      min_vnd=term.min_vnd, max_vnd=term.max_vnd)
        if term.payment_fee_bps:
            # The marketplace component is rounded separately, as in expected_components.
            value += price(order['amount_vnd'], term.payment_fee_bps)
    except ValueError:
        return dict(quote, reason='invalid_term')
    return dict(quote, expected_vnd=value)
