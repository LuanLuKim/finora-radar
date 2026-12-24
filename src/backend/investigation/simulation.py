"""Trial R04 allocations on an in-memory match index. A trial rules hypotheses in or out; it is never evidence."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import timedelta

from backend.data_integration.models import Record
from backend.financial_intelligence.matching import (MatchIndex, batch_gaps, open_transfers, payout_conflict,
                                                     transfer_block, transfer_credits, transfer_gaps)

TRIAL_VERSION = 'allocation-trial-v1'
SIMULATION_REF = 'simulation:'
OUTSIDE = 'outside_case'

# Hard bounds of one call. Reaching any of them sets ``truncated``; uniqueness never depends on the search.
MAX_PAIRS = 8             # pairs in one stated hypothesis
MAX_GROUPS = 5            # independent groups reported when the tool enumerates
MAX_GROUP_RECORDS = 40    # credits and payments explored in one group
MAX_ALTERNATIVES = 12     # complete allocations listed; also the most pairs shown per group
MAX_STEPS = 5000          # search nodes

# Search hints for records worth ruling out. They are not a matching tolerance: R04 stays exact.
NEAR_DAYS, NEAR_VND, MAX_LEADS = 30, 10_000, 8

_NEEDED = {
    'ambiguous': 'Chứng từ chỉ rõ khoản báo có thuộc giao dịch nào: nội dung chuyển khoản, biên lai của người trả '
                 'hoặc xác nhận của ngân hàng.',
    'amount_differs': 'Chứng từ giải thích phần chênh, ví dụ phí chuyển tiền hoặc lần trả còn thiếu.',
    'outside_window': 'Ngày khởi tạo và ngày ghi có đúng theo chứng từ ngân hàng.',
    'credit_allocated': 'Chứng từ cho thấy khoản báo có thuộc giao dịch này thay vì khoản đã ghép.',
    'payment_matched': 'Biên lai của cả hai khoản báo có để loại khả năng khách trả hai lần.',
    'partner_route': 'Bảng kê của đối tác có dòng cho đơn này.',
    'batch_reference': 'Mã chuyển tiền của đối tác cho lô này.',
    'wrong_account': 'Xác nhận của đối tác về tài khoản nhận tiền của lô.',
    'batch_total': 'Bảng kê chi tiết và chứng từ chuyển tiền giải thích phần lệch của lô.',
    'payout_reversed': 'Thông báo đảo lệnh và chứng từ của lần chuyển lại.',
    'group_payment': 'Bảng phân bổ của người trả cho từng giao dịch.',
    'no_candidate': 'Sao kê đủ ngày và biên lai chuyển khoản của người trả.',
}


def _money(value: int) -> str:
    return f'{value:,} đ'.replace(',', '.')


def _day(value) -> str:
    return f'{value:%d/%m/%Y}'


def _name(ref: str) -> str:
    return 'một khoản ngoài hồ sơ này' if ref == OUTSIDE else ref.split(':', 1)[-1]


def transfer_leads(ix: MatchIndex, refs: Iterable[str], window_days: int) -> dict[str, Record]:
    """Credits and rival payments an investigator must rule out before explaining an unmatched transfer."""
    matched = set(ix.bank_payment.values())
    mine = [p for p in open_transfers(ix) if p.ref.short() in refs and p.key not in matched]
    credits, leads = transfer_credits(ix), {}
    for p in mine:
        start, near = p.get('initiated_at').date(), []
        for b in credits:
            gaps = transfer_gaps(b, p, window_days)
            gap, away = abs(b.get('amount_vnd') - p.get('amount_vnd')), abs((b.get('booking_date') - start).days)
            if not gaps or gaps == ('outside_window',) and away <= NEAR_DAYS or gaps == (
                    'amount_differs',) and gap <= NEAR_VND:
                near.append((len(gaps), gap, away, b.key, b))
        for *_, b in sorted(near, key=lambda row: row[:4])[:MAX_LEADS]:
            leads[b.ref.short()] = b
            if not transfer_gaps(b, p, window_days):
                rivals = [q for q in open_transfers(ix) if not transfer_gaps(b, q, window_days)]
                leads.update((q.ref.short(), q) for q in sorted(rivals, key=lambda q: q.key)[:MAX_LEADS])
    return leads


def batch_open(ix: MatchIndex, sid: str) -> bool:
    return sid in ix.unbalanced_settlements or sid not in ix.bank_by_settlement and sid not in ix.netted_settlements


def batch_leads(ix: MatchIndex, records: Mapping[str, Record]) -> dict[str, Record]:
    """The unreconciled batches this case's own statement lines belong to, with the credits that could be theirs."""
    leads = {}
    for sid in sorted({row.get('settlement_id') for row in records.values() if row.collection == 'settlement_lines'}):
        s = ix.settlements.get(sid)
        if s is None or not batch_open(ix, sid):
            continue
        ref, net = s.get('bank_reference'), s.get('net_vnd')
        free = [b for b in transfer_credits(ix) if b.key not in ix.bank_payment]
        tied = [b for b in ix.bank_lines.values() if ref and b.get('end_to_end_id') == ref]
        equal = [b for b in free if b.get('amount_vnd') == net and b not in tied]
        leads.update((row.ref.short(), row) for row in (s, *tied[:MAX_LEADS], *equal[:MAX_LEADS]))
    return leads


class AllocationTrial:
    """Hypotheses over one case. Holds an index rebuilt from the snapshot and no store."""

    def __init__(self, ix: MatchIndex, visible: Mapping[str, Record], expected_net: Mapping[str, int | None],
                 window_days: int) -> None:
        self.ix, self.visible, self.expected_net, self.window = ix, visible, expected_net, window_days
        self.credit_of = {pid: key for key, pid in ix.bank_payment.items()}
        self.batch_of = {b.key: sid for sid, rows in ix.bank_by_settlement.items() for b in rows}
        self.credits = {b.key: b for b in transfer_credits(ix)}
        self.payments = {p.key: p for p in open_transfers(ix)}
        # Pairs the engine has already allocated leave the graph: each credit is used once.
        self.pays_for, self.credits_for = defaultdict(list), defaultdict(list)
        self.fits = defaultdict(int)
        for b in sorted(self.credits.values(), key=lambda row: row.key):
            for p in sorted(self.payments.values(), key=lambda row: row.key):
                if transfer_gaps(b, p, window_days):
                    continue
                self.fits['b', b.key] += 1
                self.fits['p', p.key] += 1
                if b.key not in ix.bank_payment and p.key not in self.credit_of:
                    self.pays_for[b.key].append(p.key)
                    self.credits_for[p.key].append(b.key)
        self.sharing = defaultdict(int)
        for s in ix.settlements.values():
            if s.get('bank_reference'):
                self.sharing[s.get('bank_reference')] += 1

    # ------------------------------------------------------------------ entry points
    def refs(self) -> dict[str, list[str]]:
        """Records that still have an allocation question, named so a hypothesis can use them."""
        targets = [ref for ref in self._seen('payments') if self._open(ref)]
        batches = [ref for ref in self._seen('settlements') if batch_open(self.ix, ref.split(':', 1)[1])]
        sources = [ref for ref in self._seen('bank_statement') if self._free(ref) or
                   f"settlements:{self.batch_of.get(ref.split(':', 1)[1])}" in batches]
        return dict(sources=sources[:16], targets=(targets + batches)[:16]) if targets or batches else {}

    def run(self, hypothesis: Iterable[Mapping[str, str]] = ()) -> list[dict]:
        pairs = list(dict.fromkeys((item['source'], item['target']) for item in hypothesis))
        return [self._stated(pairs)] if pairs else self._enumerate()

    # ------------------------------------------------------------------ one stated hypothesis
    def _stated(self, pairs: list[tuple[str, str]]) -> dict:
        by_target, by_source = defaultdict(list), defaultdict(list)
        for source, target in pairs:
            by_target[target].append(source)
            by_source[source].append(target)
        rows = [self._pair(source, target, by_target[target]) for source, target in pairs]
        conflicts = [self._conflict('credit_reused', source, targets) for source, targets in by_source.items()
                     if len(targets) > 1]
        conflicts += [self._conflict('payment_split', target, sources) for target, sources in by_target.items()
                      if len(sources) > 1 and not target.startswith('settlements:')]
        states = {row['status'] for row in rows}
        outcome = ('infeasible' if conflicts or 'infeasible' in states else 'ambiguous' if 'ambiguous' in states
                   else 'confirmed' if states == {'confirmed'} else 'unique')
        nodes = {tuple(ref.split(':', 1)) for pair in pairs for ref in pair}
        payments, credits, cut = self._group({key for kind, key in nodes if kind == 'payments'},
                                             {key for kind, key in nodes if kind == 'bank_statement'})
        found, searched = self._allocations(credits)
        others = [plan for plan in found if not set(pairs) <= set(plan)]
        refs = {ref for pair in pairs for ref in pair} | self._refs(payments, credits)
        batches = [self._batch(target.split(':', 1)[1], sources)[1] for target, sources in by_target.items()
                   if target.startswith('settlements:')]
        return self._result('stated', outcome, rows, conflicts, [], others, cut or searched, refs, pairs, batches)

    def _pair(self, source: str, target: str, sources: list[str]) -> dict:
        kinds = source.split(':', 1)[0], target.split(':', 1)[0]
        a, b = source.split(':', 1)[1], target.split(':', 1)[1]
        if kinds == ('bank_statement', 'payments'):
            status, reasons, extra = self._transfer(a, b)
        elif kinds == ('bank_statement', 'settlements'):
            reasons, detail = self._batch(b, sources, a)
            status, extra = 'infeasible' if reasons else 'confirmed', {}
            if reasons and detail['bank_vnd'] == detail['header_vnd'] == detail['lines_vnd']:
                reasons.append(('totals_equal', 'Tổng tiền bằng nhau, nhưng riêng số tiền chưa đủ để ghép.'))
            reasons = reasons or [('confirmed', 'Mã chuyển tiền, tài khoản và tổng lô đều khớp.')]
        elif kinds[0] == 'settlement_lines' and kinds[1] in ('payments', 'sales_orders'):
            status, reasons, extra = self._line(a, b if kinds[1] == 'sales_orders' else self.ix.pay_order.get(b))
        else:
            status, extra = 'infeasible', {}
            reasons = [('unsupported_pair', 'Chỉ thử được báo có với giao dịch chuyển khoản hoặc lô đối soát, '
                                            'và dòng bảng kê với đơn.')]
        return dict(source=source, target=target, status=status, reasons=[code for code, _ in reasons],
                    text=' '.join(text for _, text in reasons), **extra)

    def _transfer(self, bid: str, pid: str) -> tuple[str, list, dict]:
        ix, b, p = self.ix, self.ix.bank_lines[bid], self.ix.payments[pid]
        reasons, extra = [], {}
        owner = (f'settlements:{self.batch_of[bid]}' if bid in self.batch_of else
                 f'payments:{ix.bank_payment[bid]}' if ix.bank_payment.get(bid, pid) != pid else None)
        if owner:
            owner = self._shown(owner)
            extra['allocated_to'] = owner
            reasons.append(('credit_allocated', f'Báo có {bid} đã phân bổ cho {_name(owner)}.'))
        elif bid not in self.credits:
            reasons.append(('not_customer_credit', f'Dòng sao kê {bid} không phải khoản khách chuyển đến.'))
        block = transfer_block(ix, p)
        if block:
            text = {'payment_captured': 'đã ghi nhận thu tiền, không còn khoản mở để ghép',
                    'settled_by_partner': 'được trả qua bảng kê đối tác',
                    'no_amount': 'chưa có số tiền'}.get(block, 'không phải chuyển khoản trực tiếp')
            reasons.append((block, f'Giao dịch {pid} {text}.'))
        else:
            for gap in transfer_gaps(b, p, self.window):
                if gap == 'amount_differs':
                    extra['difference_vnd'] = b.get('amount_vnd') - p.get('amount_vnd')
                    reasons.append((gap, f"Số tiền lệch {_money(abs(extra['difference_vnd']))}: báo có "
                                         f"{_money(b.get('amount_vnd'))}, giao dịch {_money(p.get('amount_vnd'))}."))
                else:
                    start = p.get('initiated_at').date()
                    reasons.append((gap, f"Ngày ghi có {_day(b.get('booking_date'))} ngoài khoảng {_day(start)} đến "
                                         f'{_day(start + timedelta(days=self.window))}.'))
            other = self.credit_of.get(pid)
            if other and other != bid:
                other = self._shown(f'bank_statement:{other}')
                extra['matched_credit'] = other
                reasons.append(('payment_matched', f'Giao dịch {pid} đã khớp với báo có {_name(other)}.'))
        if reasons:
            return 'infeasible', reasons, extra
        if ix.bank_payment.get(bid) == pid:
            rivals = self.fits['b', bid] + self.fits['p', pid] - 2
            # A payer name only narrows candidates. Say so when it was the deciding factor.
            return 'confirmed', [('confirmed', 'Quy tắc đã ghép cặp này.' + (
                f' Tên người trả là điểm phân biệt với {rivals} khả năng khác cùng số tiền và ngày.' if rivals else ''))
            ], dict(other_candidates=rivals)
        rivals = len(self.pays_for[bid]) + len(self.credits_for[pid]) - 2
        if rivals:
            return 'ambiguous', [('ambiguous', f'Đúng số tiền và ngày, nhưng còn {rivals} khả năng khác cũng khớp.')
                                 ], dict(other_candidates=rivals)
        return 'feasible', [('only_remaining', 'Khả năng duy nhất còn lại sau khi loại các khoản đã ghép. '
                             'Hệ thống vẫn để chưa phân bổ.')], dict(other_candidates=0)

    def _line(self, line_id: str, oid: str | None) -> tuple[str, list, dict]:
        got = self.ix.line_order.get(line_id)
        if got and got == oid:
            return 'confirmed', [('confirmed', 'Dòng bảng kê mang đúng mã đơn hoặc mã giao dịch.')], {}
        if got:
            owner = self._shown(f'sales_orders:{got}')
            return 'infeasible', [('credit_allocated', f'Dòng {line_id} đã phân bổ cho {_name(owner)}.')
                                  ], dict(allocated_to=owner)
        return 'infeasible', [('no_order_reference', f'Dòng {line_id} không có mã đơn hoặc mã giao dịch khớp.')], {}

    def _batch(self, sid: str, sources: Iterable[str] = (), only: str | None = None) -> tuple[list, dict]:
        """A payout covers many orders net of fees. Match its reference, account and totals; never pick orders."""
        ix, s = self.ix, self.ix.settlements[sid]
        linked = ix.bank_by_settlement.get(sid, [])
        stated = [ix.bank_lines[key] for key in ([only] if only else [ref.split(':', 1)[1] for ref in sources
                                                                      if ref.startswith('bank_statement:')])]
        rows = {b.key: b for b in (*linked, *(ix.bank_lines[ref.split(':', 1)[1]] for ref in sources
                                              if ref.startswith('bank_statement:')))}
        ref, reasons = s.get('bank_reference'), []
        for b in stated:
            owner = (f'settlements:{self.batch_of[b.key]}' if self.batch_of.get(b.key, sid) != sid else
                     f'payments:{ix.bank_payment[b.key]}' if b.key in ix.bank_payment else None)
            if owner:
                reasons.append(('credit_allocated', f'Báo có {b.key} đã phân bổ cho {_name(self._shown(owner))}.'))
            if not ref:
                reasons.append(('missing_reference', f'Lô {sid} chưa có mã chuyển tiền để đối chiếu.'))
            elif b.get('end_to_end_id') != ref:
                reasons.append(('reference_differs', f'Báo có {b.key} không mang mã chuyển tiền của lô {sid}.'))
            elif conflict := payout_conflict(s, [b], self.sharing[ref]):
                reasons.append((conflict, 'Nhiều lô dùng chung mã chuyển tiền.' if conflict == 'reference_shared' else
                                f'Báo có {b.key} vào tài khoản khác với tài khoản của lô {sid}.'))
        lines = ix.lines_by_settlement.get(sid, [])
        totals = (sum(x.get('amount_vnd') for x in lines) if lines else None, s.get('net_vnd'),
                  sum(b.get('amount_vnd') for b in rows.values()) if rows else None)
        gaps = batch_gaps(*totals)
        if 'lines' in gaps:
            reasons.append(('lines_differ', f"Tổng dòng kê lệch tổng lô {_money(abs(gaps['lines']))}."))
        if 'bank' in gaps:
            reversed_ = any(b.get('amount_vnd') < 0 for b in rows.values())
            reasons.append(('payout_reversed' if reversed_ else 'amount_differs',
                            f"Tiền về ngân hàng lệch tổng lô {_money(abs(gaps['bank']))}"
                            + (' vì khoản chuyển đã bị đảo.' if reversed_ else '.')))
        nets = defaultdict(int)
        for line in lines:
            nets[ix.line_order.get(line.key)] += line.get('amount_vnd')
        mine = [oid for oid in self.expected_net if oid in nets]
        paid, planned = sum(nets[oid] for oid in mine), [self.expected_net[oid] for oid in mine]
        text = f'Lô {sid} ghi {_money(paid)} sau phí cho {len(mine)} đơn trong hồ sơ'
        if None not in planned and paid != sum(planned):
            text += f' (lệch mức dự kiến {_money(abs(paid - sum(planned)))})'
        others = nets.keys() - {None, *mine}
        text += f', kèm {len(others)} đơn khác' * bool(others)
        text += f' và {_money(nets[None])} không gắn đơn' * bool(nets.get(None)) + '.'
        detail = dict(text=text, settlement=f'settlements:{sid}', lines_vnd=totals[0], header_vnd=totals[1], bank_vnd=totals[2],
                      case_orders=[dict(order=f'sales_orders:{oid}', net_vnd=nets[oid],
                                        expected_net_vnd=self.expected_net[oid]) for oid in mine[:MAX_ALTERNATIVES]],
                      other_orders=len(others), other_orders_vnd=sum(nets[oid] for oid in others),
                      no_order_vnd=nets.get(None, 0))
        return reasons, detail

    def _conflict(self, kind: str, shared: str, others: list[str]) -> dict:
        """One credit for several payments, or several credits for one, is outside R04 even when the sums agree."""
        amounts = [self._face(ref) for ref in (shared, *others)]
        gap = sum(amounts[1:]) - amounts[0] if None not in amounts else None
        text = (f'{_name(shared)} được dùng cho {len(others)} khoản.' if kind == 'credit_reused' else
                f'{_name(shared)} được ghép với {len(others)} báo có.') + ' Quy tắc chỉ cho một báo có với một giao dịch.'
        if gap is not None:
            text += ' Tổng số tiền bằng nhau.' if gap == 0 else f' Tổng số tiền lệch {_money(abs(gap))}.'
        return dict(kind=kind, ref=shared, refs=others, difference_vnd=gap, text=text)

    # ------------------------------------------------------------------ enumerate what the case leaves open
    def _enumerate(self) -> list[dict]:
        open_, settled, done = [], [], set()
        pays = [ref.split(':', 1)[1] for ref in self._seen('payments')]
        near = [ref.split(':', 1)[1] for ref in self._seen('bank_statement') if ref.split(':', 1)[1] in self.credits]
        for pid in (pid for pid in pays if pid in self.payments):
            if pid in done:
                continue
            if pid in self.credit_of:
                source = self._shown(f'bank_statement:{self.credit_of[pid]}')
                if source != OUTSIDE:
                    settled.append(lambda source=source, pid=pid: self._stated([(source, f'payments:{pid}')])
                                   | {'mode': 'enumerated'})
                continue
            group = payments, credits, _ = self._group({pid}, set())
            done |= payments
            open_.append(lambda group=group: self._open_group(*group, near))
        for sid in (ref.split(':', 1)[1] for ref in self._seen('settlements')):
            (open_ if batch_open(self.ix, sid) else settled).append(lambda sid=sid: self._batch_group(sid))
        queue = open_ + settled
        rows = [build() for build in queue[:MAX_GROUPS]]
        for row in rows if len(queue) > MAX_GROUPS else ():
            row.update(truncated=True, omitted_groups=len(queue) - MAX_GROUPS)
        return rows

    def _open_group(self, payments: set, credits: set, cut: bool, near: list[str]) -> dict:
        found, searched = self._allocations(credits)
        edges = [(self._shown(f'bank_statement:{b}'), self._shown(f'payments:{p}'), b, p)
                 for b in sorted(credits) for p in self.pays_for[b]]
        rows = [self._pair(f'bank_statement:{b}', f'payments:{p}', []) | dict(source=source, target=target)
                for source, target, b, p in edges[:MAX_ALTERNATIVES]]
        shown = [f'payments:{pid}' for pid in sorted(payments) if f'payments:{pid}' in self.visible]
        rejected = [self._pair(f'bank_statement:{b}', target, []) for target in shown for b in near if b not in credits]
        outcome = 'no_candidate' if not edges else 'unique' if len(edges) == 1 else 'ambiguous'
        # A credit that was looked at and ruled out is still money nobody has allocated.
        loose = set() if edges else {b for b in near if b not in self.pays_for}
        return self._result('enumerated', outcome, rows, [], rejected[:MAX_ALTERNATIVES], found,
                            cut or searched or len(edges) > MAX_ALTERNATIVES or len(rejected) > MAX_ALTERNATIVES,
                            self._refs(payments, credits | loose), found[0] if outcome == 'unique' else [], [])

    def _batch_group(self, sid: str) -> dict:
        s, target = self.ix.settlements[sid], f'settlements:{sid}'
        ref = s.get('bank_reference')
        tied, similar = [], []
        for source in self._seen('bank_statement'):
            b = self.visible[source]
            if self.batch_of.get(b.key) == sid or ref and b.get('end_to_end_id') == ref:
                tied.append(source)
            elif self._free(source) and b.get('amount_vnd') == s.get('net_vnd'):
                similar.append(source)
        sources = tied[:MAX_PAIRS]
        rows = [self._pair(source, target, sources) for source in sources]
        # An equal total without the partner's reference is a lead to verify, not a second payout.
        rejected = [self._pair(source, target, [source]) for source in similar[:MAX_PAIRS]]
        outcome = ('no_candidate' if not rows else
                   'infeasible' if any(row['status'] == 'infeasible' for row in rows) else 'confirmed')
        return self._result('enumerated', outcome, rows, [], rejected, [], max(len(tied), len(similar)) > MAX_PAIRS,
                            {target, *sources, *similar[:MAX_PAIRS]}, [], [self._batch(sid, sources)[1]])

    def _group(self, payments: set[str], credits: set[str]) -> tuple[set, set, bool]:
        """Connected candidates that compete with the given records."""
        todo = [('p', key) for key in sorted(payments)] + [('b', key) for key in sorted(credits)]
        seen = set(todo)
        while todo:
            kind, key = todo.pop(0)
            linked = [('b', b) for b in self.credits_for.get(key, ())] if kind == 'p' else [
                ('p', p) for p in self.pays_for.get(key, ())]
            for node in linked:
                if node not in seen:
                    if len(seen) >= MAX_GROUP_RECORDS:
                        return self._split(seen, True)
                    seen.add(node)
                    todo.append(node)
        return self._split(seen, False)

    @staticmethod
    def _split(seen: set, cut: bool) -> tuple[set, set, bool]:
        return {key for kind, key in seen if kind == 'p'}, {key for kind, key in seen if kind == 'b'}, cut

    def _allocations(self, credits: set[str]) -> tuple[list[list[tuple[str, str]]], bool]:
        """Every complete way to use these credits once each, up to the documented bounds."""
        order = [key for key in sorted(credits) if self.pays_for.get(key)]
        plans, steps, cut = [], 0, False

        def walk(index: int, used: dict[str, str]) -> None:
            nonlocal steps, cut
            steps += 1
            if cut or steps > MAX_STEPS:
                cut = True
                return
            if index == len(order):
                taken = set(used.values())
                if used and not any(b not in used and any(p not in taken for p in self.pays_for[b]) for b in order):
                    if len(plans) == MAX_ALTERNATIVES:
                        cut = True
                        return
                    plans.append([(self._shown(f'bank_statement:{b}'), self._shown(f'payments:{p}'))
                                  for b, p in used.items()])
                return
            key = order[index]
            for pid in self.pays_for[key]:
                if pid not in used.values():
                    walk(index + 1, {**used, key: pid})
            walk(index + 1, used)

        walk(0, {})
        return plans, cut

    # ------------------------------------------------------------------ balances and wording
    def _result(self, mode: str, outcome: str, rows: list, conflicts: list, rejected: list, plans: list, truncated: bool,
                refs: set[str], pairs: Iterable[tuple[str, str]], batches: list) -> dict:
        before = dict(open_vnd=sum(map(self._open, refs)), unallocated_vnd=sum(map(self._free, refs)))
        moved = {ref: self._open(ref) or self._free(ref) for pair in pairs for ref in pair if ref in self.visible}
        proved = dict(open_vnd=before['open_vnd'] - sum(n for ref, n in moved.items() if self._open(ref)),
                      unallocated_vnd=before['unallocated_vnd'] - sum(n for ref, n in moved.items() if self._free(ref)))
        after = proved if outcome == 'unique' else before
        codes = [code for row in (*rows, *(rejected if outcome == 'no_candidate' else ())) for code in row['reasons']]
        codes += ['group_payment'] * bool(conflicts) + ['no_candidate'] * (outcome == 'no_candidate' and not batches)
        groups = {'only_remaining': 'ambiguous', 'not_direct_transfer': 'partner_route', 'settled_by_partner': 'partner_route',
                  'no_order_reference': 'partner_route', 'missing_reference': 'batch_reference',
                  'reference_differs': 'batch_reference', 'reference_shared': 'batch_reference',
                  'lines_differ': 'batch_total'}
        if batches:
            groups['amount_differs'] = 'batch_total'
            codes += ['batch_reference'] * (outcome == 'no_candidate')
        needed = list(dict.fromkeys(_NEEDED[key] for code in codes if (key := groups.get(code, code)) in _NEEDED))
        kept = (f"Giữ {_money(after['open_vnd'])} còn mở và {_money(after['unallocated_vnd'])} chưa phân bổ."
                if any(after.values()) else 'Số dư giữ nguyên.')
        first = next((item['text'] for item in (*conflicts, *(row for row in rows if row['status'] == 'infeasible'))), '')
        count = f"{'hơn ' if truncated else ''}{len(plans) + (mode == 'stated')}"
        summary = {
            'confirmed': 'Khớp với phân bổ hệ thống đang ghi nhận.',
            'unique': f'Chỉ còn một cách phân bổ hợp lệ. Vẫn cần chứng từ mục đích trước khi ghép. '
                      f"Nếu ghép, còn mở {_money(after['open_vnd'])} và chưa phân bổ {_money(after['unallocated_vnd'])}.",
            'ambiguous': f'Có {count} cách phân bổ cùng hợp lệ nên chưa thể chọn. {kept}',
            'infeasible': f"{'Chưa đối chiếu được lô.' if batches else 'Không ghép được.'} {first} {kept}",
            'no_candidate': ('Chưa thấy báo có mang mã chuyển tiền của lô. ' if batches else
                             'Không có báo có nào khớp cả số tiền và khoảng ngày. ') + kept,
        }[outcome]
        result = dict(basis='simulation_only', mode=mode, outcome=outcome, unique=outcome == 'unique' or (
                          outcome == 'confirmed' and not any(row.get('other_candidates') for row in rows)),
                      summary=summary, pairs=rows, conflicts=conflicts, rejected=rejected,
                      alternatives=[[list(pair) for pair in plan] for plan in plans], truncated=truncated,
                      before=before, after=after, needed=needed)
        if outcome == 'ambiguous' and mode == 'stated':
            result['if_proved'] = proved
        if batches:
            result['batches'] = batches
        return result

    def _seen(self, collection: str) -> list[str]:
        return [ref for ref in self.visible if ref.startswith(collection + ':')]

    def _shown(self, ref: str) -> str:
        return ref if ref in self.visible else OUTSIDE

    def _refs(self, payments: set[str], credits: set[str]) -> set[str]:
        return {ref for ref in (*(f'payments:{key}' for key in payments), *(f'bank_statement:{key}' for key in credits))
                if ref in self.visible}

    def _open(self, ref: str) -> int:
        kind, key = ref.split(':', 1)
        if kind == 'settlements':
            return (self.ix.settlements[key].get('net_vnd') or 0) if key not in self.ix.bank_by_settlement else 0
        return self.payments[key].get('amount_vnd') if kind == 'payments' and key in self.payments \
            and key not in self.credit_of else 0

    def _free(self, ref: str) -> int:
        kind, key = ref.split(':', 1)
        return self.credits[key].get('amount_vnd') if kind == 'bank_statement' and key in self.credits \
            and key not in self.ix.bank_payment else 0

    def _face(self, ref: str) -> int | None:
        kind, key = ref.split(':', 1)
        row = {'bank_statement': self.ix.bank_lines, 'payments': self.ix.payments}.get(kind, {}).get(key)
        return row.get('amount_vnd') if row else None


def compact(row: dict) -> dict:
    """The part of a trial an accountant needs; the full search result stays in the model turn."""
    keep = ('basis', 'mode', 'outcome', 'summary', 'truncated', 'before', 'after', 'needed')
    pair = ('source', 'target', 'status', 'text')
    return {**{key: row[key] for key in keep}, 'alternatives': len(row['alternatives']),
            'conflicts': [item['text'] for item in row['conflicts']],
            'batches': [item['text'] for item in row.get('batches', ())],
            'pairs': [{key: item[key] for key in pair} for item in (*row['pairs'], *row['rejected'])[:MAX_ALTERNATIVES]]}
