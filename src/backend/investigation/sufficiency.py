"""H6. Decide whether the evidence on file is enough for each conclusion about one order. No model is involved.

The checks read source records, not the engine's result, so they are a second opinion on it. The only thing taken from the
engine is the list of open obligations, which can block a proposal but never support one.
"""
from __future__ import annotations

from datetime import date, datetime

from backend.common.fee_terms import instant, replaced_ids
from .evidence_graph import Graph, Index, Row

PSP, RECEIVED, AMOUNT, READY = CLAIMS = ('PSP_RECORDED', 'MERCHANT_RECEIVED', 'AMOUNT_CORRECT', 'READY_TO_RESOLVE')
VERIFIED, SUPPORTED, INSUFFICIENT, CONFLICTING, UNAVAILABLE = STATUSES = (
    'VERIFIED', 'SUPPORTED', 'INSUFFICIENT', 'CONFLICTING', 'UNAVAILABLE')
NEXT = {
    'PAYMENT': 'Lấy giao dịch thành công của đơn từ cổng thanh toán', 'PSP_BATCH': 'Chờ hoặc hỏi lô quyết toán của đối tác',
    'BATCH_LINES': 'Xin lại file quyết toán đủ dòng', 'BATCH_PAID': 'Hỏi đối tác trạng thái chuyển tiền của lô',
    'BANK_CREDIT': 'Lấy sao kê của ngày nhận tiền', 'BANK_FILE': 'Chờ sao kê của ngày này khả dụng trở lại',
    'CREDIT_NOT_REVERSED': 'Hỏi ngân hàng lý do đảo khoản ghi Có', 'CONTRACT_TERM': 'Tìm biểu phí áp dụng cho ngày giao dịch',
    'FEE_TERM_SUPPORTED': 'Tính tay loại phí chưa được hỗ trợ', 'REFUND_RECORD': 'Lấy chứng từ hoàn tiền',
    'REFUND_LINE': 'Hỏi đối tác vì sao khoản hoàn chưa có trong lô', 'OPEN_OBLIGATION': 'Xử lý khoản còn mở của đơn',
    'CONFLICT': 'Nhờ người có thẩm quyền chọn nguồn đúng', PSP: 'Xác minh đối tác đã ghi nhận chuyển',
    RECEIVED: 'Xác minh ngân hàng đã nhận tiền', AMOUNT: 'Xác minh số tiền theo hợp đồng'}
_OTHER_FEES = ('commission_bps', 'payment_fee_bps', 'withholding_bps', 'tiers', 'volume_tiers')


def _day(value) -> str | None:
    if isinstance(value, (date, datetime)):
        value = value.isoformat()
    return value[:10] if value else None


class _Reader:
    """Reads for one claim. Every lookup is written to the graph; a repeated lookup in one order is read once."""

    def __init__(self, index: Index, graph: Graph, merchant: str, order: str):
        self.index, self.graph, self.merchant, self.order, self.memo = index, graph, merchant, order, {}

    def claim(self, name: str, children=()) -> None:
        self.at = (self.merchant, self.order, name)
        self.graph.start(self.at, [(self.merchant, self.order, c) for c in children])

    def find(self, kind: str, by: str, value) -> list[Row]:
        if value in (None, ''):
            return []
        lookup = (self.merchant, kind, by, value)
        if lookup not in self.memo:
            self.memo[lookup] = self.index.find(lookup)
        self.graph.note(self.at, lookup, self.memo[lookup])
        return self.memo[lookup]


def _ids(rows) -> list[str]:
    return sorted({row.id for row in rows})


def _batches(read: _Reader) -> dict:
    """Payments of the order, and each batch that carries them with all its lines."""
    paid = [p for p in read.find('payments', 'order_id', read.order) if p.fields.get('status') == 'success']
    own = [line for p in paid for line in read.find('settlement_lines', 'provider_txn_id', p.fields.get('provider_txn_id'))]
    carried = {line.fields.get('provider_txn_id') for line in own}
    batches = {sid: (read.find('settlements', 'settlement_id', sid), read.find('settlement_lines', 'settlement_id', sid))
               for sid in sorted({line.fields['settlement_id'] for line in own if line.fields.get('settlement_id')})}
    return dict(paid=paid, own=own, batches=batches,
                uncarried=[p for p in paid if p.fields.get('provider_txn_id') not in carried])


def _psp(read: _Reader) -> dict:
    read.claim(PSP)
    facts = _batches(read)
    missing, against = set(), []
    if not facts['paid']:
        missing.add('PAYMENT')
    if facts['uncarried']:
        missing.add('PSP_BATCH')
    for heads, lines in facts['batches'].values():
        if len(heads) > 1:
            against += heads
        elif not heads:
            missing.add('PSP_BATCH')
        elif sum(line.fields['amount_vnd'] for line in lines) != heads[0].fields['net_vnd']:
            missing.add('BATCH_LINES')
        elif heads[0].fields.get('status') != 'paid' or not heads[0].fields.get('bank_reference'):
            missing.add('BATCH_PAID')
    support = facts['paid'] + facts['own'] + [h for heads, _ in facts['batches'].values() for h in heads]
    return dict(support=support, against=against, missing=missing, hint=bool(facts['own']))


def _received(read: _Reader, psp: dict) -> dict:
    read.claim(RECEIVED, (PSP,))
    facts = _batches(read)
    missing, against, support, conflict, gone = set(psp['missing']), [], [], bool(psp['against']), False
    for heads, _ in facts['batches'].values():
        for head in heads:
            rows = [r for r in read.find('bank_statement', 'end_to_end_id', head.fields.get('bank_reference'))
                    if r.fields.get('account_no') == head.fields.get('bank_account_no')]
            plus, minus = ([r for r in rows if r.fields['amount_vnd'] * sign > 0] for sign in (1, -1))
            support += plus
            if minus:
                against += minus
                missing.add('CREDIT_NOT_REVERSED')
            elif not plus:
                lost = read.find('source_gaps', 'source', f"bank:{_day(head.fields.get('settlement_date'))}")
                gone = gone or bool(lost)
                missing.add('BANK_FILE' if lost else 'BANK_CREDIT')
            elif sum(r.fields['amount_vnd'] for r in plus) != head.fields['net_vnd']:
                conflict, against = True, against + [head, *plus]
    return dict(support=support, against=against + psp['against'], missing=missing, conflict=conflict, unavailable=gone,
                hint=bool(support or facts['batches']) and 'CREDIT_NOT_REVERSED' not in missing)


def _processing_fee(amount, bps, fixed, minimum, maximum):
    """Independent H6 arithmetic. None means the supplied terms cannot be checked."""
    if any(type(v) is not int or v < 0 for v in (amount, bps, fixed)):
        return None
    low = 0 if minimum is None else minimum
    if type(low) is not int or low < 0 or (maximum is not None and (type(maximum) is not int or maximum < low)):
        return None
    whole, fraction = divmod(amount * bps, 10000)
    rounded = max(low, whole + int(fraction >= 5000))
    return (rounded if maximum is None else min(maximum, rounded)) + fixed


def _contract(read: _Reader, payment: Row):
    day = _day(payment.fields.get('completed_at'))
    known = [c for c in read.find('contracts', 'method_code', payment.fields.get('method_code'))
             if c.fields.get('provider_code') == payment.fields.get('provider_code')
             and (not c.fields.get('received_at') or instant(c.fields['received_at']) <= instant(read.index.as_of))]
    rows = [c for c in known if day and _day(c.fields['effective_from']) <= day
            and (not c.fields.get('effective_to') or day <= _day(c.fields['effective_to']))]
    links = {c.key: (c.fields.get('rail_code'), c.fields.get('received_at'), c.fields.get('supersedes'))
             for c in known}
    try:
        replaced = replaced_ids(links, {c.key for c in rows})
    except ValueError:
        return rows, True
    return [c for c in rows if c.key not in replaced], False


def _amount(read: _Reader, received: dict, order: Row | None) -> dict:
    read.claim(AMOUNT, (RECEIVED,))
    facts = _batches(read)
    missing, against, support, policy, conflict = set(), [], [], set(), False
    if received['status'] != VERIFIED:
        missing.add(RECEIVED)
    of = lambda kind, txn=None: [r for r in facts['own'] if r.fields['line_type'] == kind and (txn is None or r.fields['provider_txn_id'] == txn)]
    for payment in facts['paid']:
        rows, invalid = _contract(read, payment)
        policy |= {r.key for r in rows}
        if invalid or len(rows) > 1:
            conflict, against = True, against + rows
        elif not rows:
            missing.add('CONTRACT_TERM')
        elif any(r.fields.get(name) for r in rows for name in _OTHER_FEES):
            missing.add('FEE_TERM_SUPPORTED')
        else:
            term = rows[0].fields
            expected = _processing_fee(payment.fields['amount_vnd'], term.get('percent_bps'),
                                       term.get('fixed_fee_vnd', 0), term.get('min_vnd'), term.get('max_vnd'))
            if expected is None:
                missing.add('FEE_TERM_SUPPORTED')
                continue
            support += rows
            lines = of('payment_fee', payment.fields['provider_txn_id'])
            charged = -sum(r.fields['amount_vnd'] for r in lines)
            if of('sale', payment.fields['provider_txn_id']) and charged != expected:
                conflict, against = True, against + rows + lines
    refunds = {r.fields.get('provider_refund_id') or r.key: r for r in read.find('refunds', 'order_id', read.order)
               if r.fields.get('status') == 'completed'}
    lines = of('refund')
    returned, recorded = -sum(r.fields['amount_vnd'] for r in lines), sum(r.fields['amount_vnd'] for r in refunds.values())
    support += refunds.values()
    if returned != recorded and facts['own']:
        missing.add('REFUND_RECORD' if returned > recorded else 'REFUND_LINE')
    sales = of('sale')
    if order and sales and sum(r.fields['amount_vnd'] for r in sales) != order.fields['customer_payable_vnd']:
        conflict, against = True, against + [order, *sales]
    return dict(support=support, against=against, missing=missing, conflict=conflict, policy=','.join(sorted(policy)) or None,
                unavailable=received['status'] == UNAVAILABLE, hint=bool(facts['own']) and missing == {RECEIVED})


def _result(claim: str, as_of: str, facts: dict) -> dict:
    missing = sorted(facts['missing'])
    if facts.get('conflict') or (claim == PSP and facts['against']):
        status = CONFLICTING
    elif not missing:
        status = VERIFIED
    elif facts.get('unavailable'):
        status = UNAVAILABLE
    else:
        status = SUPPORTED if facts['hint'] else INSUFFICIENT
    todo = 'CONFLICT' if status == CONFLICTING else missing[0] if missing else None
    return dict(claim_id=claim, status=status, supporting_ids=_ids(facts['support']), conflicting_ids=_ids(facts['against']),
                missing_requirements=missing, as_of=as_of, policy_version=facts.get('policy'), next_action=NEXT.get(todo))


def evaluate(index: Index, merchant: str, order_id: str, graph: Graph | None = None) -> dict[str, dict]:
    read = _Reader(index, graph if graph is not None else Graph(), merchant, order_id)
    psp = _psp(read)
    order = next(iter(read.find('sales_orders', 'order_id', order_id)), None)
    if order is None:
        psp['missing'].add('PAYMENT')
    out = {PSP: _result(PSP, index.as_of, psp)}
    out[RECEIVED] = _result(RECEIVED, index.as_of, _received(read, psp))
    out[AMOUNT] = _result(AMOUNT, index.as_of, _amount(read, out[RECEIVED], order))
    read.claim(READY, (PSP, RECEIVED, AMOUNT))
    open_ = read.find('obligations', 'order_id', order_id)
    out[READY] = _result(READY, index.as_of, dict(support=[], against=open_, hint=False, policy=out[AMOUNT]['policy_version'],
        missing={c for c in (PSP, RECEIVED, AMOUNT) if out[c]['status'] != VERIFIED} | ({'OPEN_OBLIGATION'} if open_ else set())))
    return out


def assess_all(index: Index, graph: Graph) -> dict[tuple, dict]:
    return {(mid, oid, claim): result for mid, oid in index.orders()
            for claim, result in evaluate(index, mid, oid, graph).items()}


def reassess(before: Index, after: Index, graph: Graph, results: dict[tuple, dict]) -> dict:
    """Re-evaluate only the orders the graph reaches. ``full_rows_read`` is what a full pass over ``after`` would read."""
    reached, present, merged = graph.reached(before, after), set(after.orders()), dict(results)
    after.reads = 0
    for mid, oid in sorted(reached['orders']):
        for claim in CLAIMS:
            merged.pop((mid, oid, claim), None)
        if (mid, oid) in present:
            merged.update({(mid, oid, claim): r for claim, r in evaluate(after, mid, oid, graph).items()})
        else:
            for claim in CLAIMS:
                graph.drop((mid, oid, claim))
    reads, after.reads = after.reads, 0
    assess_all(after, Graph())
    full, after.reads = after.reads, 0
    # The observation time is the same for every conclusion, so moving it alone is not a change of conclusion.
    merged = {key: {**r, 'as_of': after.as_of} for key, r in merged.items()}
    bare = lambda r: r and {k: v for k, v in r.items() if k != 'as_of'}
    return dict(results=merged, changed=sorted(k for k in results.keys() | merged.keys() if bare(results.get(k)) != bare(merged.get(k))),
                orders_reassessed=len(reached['orders']), orders_total=len(present), rows_read=reads, full_rows_read=full,
                unplaced_ids=reached['unplaced'])
