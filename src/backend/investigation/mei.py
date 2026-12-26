"""MEI. Investigate one complaint, "one bill, two debit notices", with as few reads as the evidence allows.

Rules read the records, count the charges and decide whether the evidence is enough. The reading order may be learned from
verified cases; the standard of proof may not. An answer needs, in this order: how many completed charges, what came back,
and which duty each remaining charge pays. A source that is behind, from another period or missing proves nothing.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from .evidence_graph import Graph, Index, Row

HYPOTHESES = {
    'NOTICE_REPEATED': 'Chỉ thu một lần, thông báo bị gửi lặp',
    'DOUBLE_CHARGE': 'Thu hai lần cho cùng một nghĩa vụ, chưa hoàn',
    'TWO_OBLIGATIONS': 'Hai lần thu cho hai nghĩa vụ khác nhau',
    'REVERSED': 'Đã thu hai lần, một lần đã được hoàn hoặc đảo',
}
WINDOW, SETTLE = timedelta(minutes=10), timedelta(minutes=10)
BUDGET = 14
SECOND_FROM, DOUBT_FROM = 1_000_000, .05   # a second source from this amount, or from this learned chance of being wrong. Learning may only add reads
LINKED = ('DOUBLE_CHARGE', 'TWO_OBLIGATIONS')
OK, STALE, LAGGING, EMPTY, UNAVAILABLE = 'OK', 'STALE', 'LAGGING', 'EMPTY', 'UNAVAILABLE'


@dataclass(frozen=True)
class Source:
    title: str
    kind: str
    answers: str                    # charges | reversal | links
    cost: int                       # simulated units
    minutes: int                    # simulated waiting time
    provider: str


SOURCES = {
    'LEDGER': Source('Sổ giao dịch của cổng thanh toán', 'mei_ledger', 'charges', 2, 1, 'Đội vận hành cổng thanh toán'),
    'BANK': Source('Sao kê ghi nợ của ngân hàng', 'mei_bank', 'charges', 4, 60, 'Ngân hàng của khách'),
    'REVERSALS': Source('Sổ hoàn và đảo giao dịch', 'mei_reversals', 'reversal', 1, 1, 'Đội vận hành cổng thanh toán'),
    'ALLOCATION': Source('Bảng phân bổ giao dịch vào hóa đơn', 'mei_allocation', 'links', 2, 5, 'Bộ phận đối soát'),
    'INVOICES': Source('Sổ hóa đơn của bên bán', 'mei_invoices', 'links', 3, 10, 'Kế toán bên bán'),
}
FIXED = tuple(SOURCES)


@dataclass(frozen=True)
class Complaint:
    case_id: str
    merchant_id: str
    account: str
    amount_vnd: int
    partner_id: str
    notices: tuple[tuple[str, str, str | None], ...]     # notice id, time shown, entry it names if any
    opened_at: str
    channel: str = 'VI'

    @property
    def last(self) -> datetime:
        return max(datetime.fromisoformat(at) for _, at, _ in self.notices)

    @property
    def period(self) -> str:
        return self.last.isoformat()[:7]

    @property
    def context(self) -> tuple:
        """What is known before any read. The tables of a month are often late during its first days."""
        return self.partner_id, 'đầu tháng' if self.last.day <= 5 else 'trong tháng'


# ------------------------------------------------------------------------------------------------------- learned order
def _pair() -> list[int]:
    return [0, 0]


class Memory:
    """How often each source was usable, by context, how often it was wrong, and which explanation was right. Verified cases only."""
    WEIGHT = 4                                   # how many cases the wider level counts for

    def __init__(self):
        self.usable, self.verdicts, self.cases = defaultdict(_pair), defaultdict(int), 0
        self.slips, self.words = defaultdict(_pair), defaultdict(int)

    def learn(self, complaint: Complaint, source: str, usable: bool) -> None:
        for key in ((source,), (complaint.partner_id, source), (*complaint.context, source)):
            self.usable[key][0] += usable
            self.usable[key][1] += 1

    def confirm(self, complaint: Complaint, verdict: str) -> None:
        self.cases += 1
        for key in ((verdict,), (complaint.partner_id, verdict)):
            self.verdicts[key] += 1

    def rate(self, complaint: Complaint, source: str) -> float:
        rate = .5
        for key in ((source,), (complaint.partner_id, source), (*complaint.context, source)):
            good, seen = self.usable.get(key, (0, 0))
            rate = (good + self.WEIGHT * rate) / (seen + self.WEIGHT)
        return rate

    def chance(self, complaint: Complaint, open_: Iterable[str]) -> dict[str, float]:
        open_ = list(open_)
        base = {h: self.verdicts.get((h,), 0) + 1 for h in open_}
        local = {h: self.verdicts.get((complaint.partner_id, h), 0) + self.WEIGHT * base[h] / sum(base.values()) for h in open_}
        return {h: v / sum(local.values()) for h, v in local.items()}


    def compare(self, complaint: Complaint, source: str, wrong: bool) -> None:
        """What one table said alone, against the verified answer."""
        for key in ((source,), (complaint.partner_id, source)):
            self.slips[key][0] += wrong
            self.slips[key][1] += 1

    def hear(self, verdict: str, says: str | None) -> None:
        if says:
            self.words[verdict, says] += 1
            self.words[verdict] += 1

    def doubt(self, complaint: Complaint, verdict: str, source: str, says: str | None = None) -> float:
        """Chance that an answer resting on ``source`` alone is wrong: how often this partner's table slipped, how common the other
        answer is there, and how customers in each kind of case usually put it."""
        other = LINKED[verdict == LINKED[0]]
        (bad, seen), (here, count) = (self.slips.get(k, (0, 0)) for k in ((source,), (complaint.partner_id, source)))
        slip = (here + 20 * (bad + 1) / (seen + 30)) / (count + 20)
        total = sum(self.verdicts.get((v,), 0) for v in LINKED) + 2

        def weight(v):
            usual = self.verdicts.get((complaint.partner_id, v), 0) + self.WEIGHT * (self.verdicts.get((v,), 0) + 1) / total
            return usual * ((self.words.get((v, says), 0) + 1) / (self.words.get(v, 0) + 3) if says else 1)
        wrong, right = weight(other) * slip, weight(verdict) * (1 - slip)
        return wrong / (wrong + right)


@dataclass(frozen=True)
class Lesson:
    """In one context, read ``first`` before any other source that answers the same question."""
    lesson_id: str
    partner_id: str
    when: str | None
    first: str

    def fits(self, complaint: Complaint) -> bool:
        return self.partner_id == complaint.partner_id and self.when in (None, complaint.context[1])


# ------------------------------------------------------------------------------------------------------- reading
def _unready(complaint: Complaint, source: str, states: list[Row]) -> tuple[str | None, list[Row]]:
    """Why this source cannot speak about the complaint, from its period and sync time alone, and the states that can."""
    if source == 'ALLOCATION':
        current = [s for s in states if s.fields['period'] == complaint.period]
    else:
        need = datetime.fromisoformat(complaint.opened_at) if source == 'REVERSALS' else complaint.last + SETTLE
        current = [s for s in states if datetime.fromisoformat(s.fields['synced_to']) >= need]
    return None if current else UNAVAILABLE if not states else STALE if source == 'ALLOCATION' else LAGGING, current


def unready(index: Index, complaint: Complaint) -> dict[str, str]:
    """Sources not worth reading now. No record of the customer is opened for this. A source that looks ready can still disappoint."""
    found = {s: _unready(complaint, s, index.find((complaint.merchant_id, 'mei_state', 'source', f'{s}:{complaint.partner_id}')))[0] for s in SOURCES}
    return {s: status for s, status in found.items() if status}


def book(index: Index, complaint: Complaint, source: str) -> tuple | None:
    """Which table a read would open: same partner, month, sync time and attached file mean the same table for another case too."""
    states = index.find((complaint.merchant_id, 'mei_state', 'source', f'{source}:{complaint.partner_id}'))
    unusable, current = _unready(complaint, source, states)
    if unusable:
        return None
    file = lambda s: s.source_id.split('#')[0] if s.source_id.startswith('tệp ') else ''
    return source, complaint.partner_id, complaint.period, *sorted((s.fields['period'] or '', s.fields['synced_to'], file(s)) for s in current)


def observe(index: Index, complaint: Complaint, source: str, txns: tuple[str, ...] = (), graph: Graph | None = None) -> dict:
    """Read one source and say whether it may be used for this complaint."""
    spec, mid, rows = SOURCES[source], complaint.merchant_id, []
    conclusion = (mid, complaint.case_id, 'MEI')

    def find(kind, by, value):
        lookup = (mid, kind, by, value)
        found = index.find(lookup)
        if graph is not None:
            graph.note(conclusion, lookup, found)
        return found

    states = find('mei_state', 'source', f'{source}:{complaint.partner_id}')
    unusable, current = _unready(complaint, source, states)
    if spec.answers == 'charges':
        rows = [r for r in find(spec.kind, 'account', complaint.account) if r.fields['amount_vnd'] == complaint.amount_vnd and any(
            abs(datetime.fromisoformat(r.fields['at']) - datetime.fromisoformat(at)) <= WINDOW for _, at, _ in complaint.notices) and r.fields.get('status') != 'failed']
    else:
        rows = [r for txn in txns for r in find(spec.kind, 'txn_id', txn)]
        if source == 'REVERSALS':                    # a refund that failed gave nothing back
            rows = [r for r in rows if r.fields.get('status') != 'failed']
        if source == 'ALLOCATION':
            rows = [r for r in rows if r.fields['period'] == complaint.period]
    if unusable:
        status = unusable
    elif any(r.fields.get('status') == 'pending' for r in rows):
        status = LAGGING
    elif spec.answers == 'links' and {r.fields['txn_id'] for r in rows} < set(txns):
        status = EMPTY
    else:
        status = OK
    return dict(source=source, status=status, rows=rows, state_ids=[s.id for s in current or states])


def witness(index: Index, complaint: Complaint, source: str, txns: tuple[str, ...]) -> str | None:
    """The answer one table supports when it is the only one asked. Used to learn how often it slips."""
    found = observe(index, complaint, source, txns)
    bills = {r.fields['txn_id']: r.fields.get('obligation_id') or r.fields['invoice_id'] for r in found['rows']}
    if found['status'] != OK or len(txns) < 2 or set(bills) != set(txns):
        return None
    return LINKED[len(set(bills.values())) == len(txns)]


# ------------------------------------------------------------------------------------------------------- judging
def _ids(rows: Iterable[Row]) -> list[str]:
    return sorted({r.id for r in rows})


def refunds_of(rows: list[Row], charge_vnd: int) -> tuple[int, list[Row]]:
    """One charge. A repeated amount needs distinct refund identifiers to prove separate payments."""
    by_id, by_amount = defaultdict(list), defaultdict(list)
    for row in rows:
        by_amount[row.fields['amount_vnd']].append(row)
        if ref := row.fields.get('refund_id'):
            by_id[ref].append(row)
    suspect = set()
    for group in by_id.values():
        if len({r.fields['amount_vnd'] for r in group}) > 1:
            suspect.update(_ids(group))
    total = 0
    for amount, group in by_amount.items():
        refs = {r.fields.get('refund_id') for r in group}
        if len(group) > 1 and not all(refs):
            suspect.update(_ids(group))
        elif not any(r.id in suspect for r in group):
            total += amount * len(refs)
    if total > charge_vnd:
        return 0, rows
    return total, [r for r in rows if r.id in suspect]


def judge(complaint: Complaint, seen: list[dict], *, cross_check: bool = False) -> dict:
    """What the usable evidence proves so far. An unusable source is kept in ``missing`` and never counts as a denial."""
    good = {o['source']: o for o in seen if o['status'] == OK}
    rejected, decisive, conflict = {}, [], []
    amount = complaint.amount_vnd
    out = dict(verdict=None, needs=None, charged_times=None, txns=(), returned_vnd=None, net_vnd=None, review_refund_vnd=None,
               duties={}, two_sources=False, incomplete=None, foreign=[])

    def reject(name, rows, why):
        rejected.setdefault(name, dict(hypothesis=name, because=_ids(rows), why=why))

    def done(**facts):
        out.update(facts)
        out.update(open=[h for h in HYPOTHESES if h not in rejected] if out['verdict'] is None else [out['verdict']],
                   rejected=[rejected[h] for h in HYPOTHESES if h in rejected], decisive_ids=_ids(decisive), conflicting_ids=_ids(conflict))
        return out

    counts = {s: {r.fields['txn_id']: r for r in good[s]['rows']} for s in ('LEDGER', 'BANK') if s in good}
    if not counts:
        return done(needs='charges')
    charges = next(iter(counts.values()))
    named = {ref for _, _, ref in complaint.notices if ref}
    ledger, bank = (set(counts[s]) if s in counts else None for s in ('LEDGER', 'BANK'))
    lost, asked = sorted(named - ledger) if ledger is not None else [], {o['source'] for o in seen}
    if lost and bank is None and 'BANK' not in asked:
        return done(needs='charges')                 # the ledger may have lost a line, or the reference is wrong: ask someone else first
    if not all(counts.values()) and not {'LEDGER', 'BANK'} <= asked:
        return done(needs='charges')                 # the customer was notified, so a table without any entry is not an answer yet
    if lost and bank and ledger < bank and named <= bank:
        out['incomplete'] = dict(source='LEDGER', missing=sorted(bank - ledger))     # two independent sides name the entry the ledger lacks
        counts = {'BANK': counts['BANK']}
        charges = counts['BANK']
    elif lost and bank and ledger == bank:
        out['foreign'] = lost                        # ledger and bank agree, so the reference is what looks wrong: go on, but ask the customer
        named -= set(lost)
    if any(set(c) != set(charges) for c in counts.values()) or not charges or named - set(charges):
        conflict += [r for c in counts.values() for r in c.values()]
        return done(needs='conflict')
    decisive += charges.values()
    out.update(charged_times=len(charges), txns=tuple(sorted(charges)))
    if len(charges) == 1:
        for name in ('DOUBLE_CHARGE', 'TWO_OBLIGATIONS', 'REVERSED'):
            reject(name, charges.values(), 'Chỉ có một bút toán hoàn tất trong khoảng thời gian của hai thông báo.')
        return done(verdict='NOTICE_REPEATED', returned_vnd=0, net_vnd=amount, review_refund_vnd=0)
    reject('NOTICE_REPEATED', charges.values(), f'Có {len(charges)} bút toán hoàn tất, không phải thông báo lặp.')
    if 'REVERSALS' not in good:
        return done(needs='reversal')
    by_txn, returned = defaultdict(list), {}
    for r in good['REVERSALS']['rows']:
        by_txn[r.fields['txn_id']].append(r)
    for txn in charges:
        returned[txn], suspect = refunds_of(by_txn[txn], amount)
        conflict.extend(suspect)
    if conflict:
        return done(needs='reversal')
    left = [t for t in sorted(charges) if returned[t] < amount]
    decisive += good['REVERSALS']['rows']
    out.update(returned_vnd=sum(returned.values()), net_vnd=len(charges) * amount - sum(returned.values()))
    if len(left) <= 1:
        for name in ('DOUBLE_CHARGE', 'TWO_OBLIGATIONS'):
            reject(name, good['REVERSALS']['rows'], 'Một khoản đã được hoàn đủ, chỉ còn một khoản có hiệu lực.' if left else 'Mọi khoản thu đều đã được hoàn đủ.')
        return done(verdict='REVERSED', review_refund_vnd=0)
    checked = [charges[t] for t in left]
    reject('REVERSED', good['REVERSALS']['rows'] or checked, 'Sổ hoàn và đảo đã cập nhật, không có khoản nào được hoàn đủ.')
    links = {s: {r.fields['txn_id']: r for r in good[s]['rows']} for s in ('ALLOCATION', 'INVOICES') if s in good}
    # A second source is asked for when it can be had. One that was tried and cannot be used does not block the answer.
    tried = {o['source'] for o in seen}
    if not links or (cross_check and not {'ALLOCATION', 'INVOICES'} <= tried):
        return done(needs='links')
    split = [r for s in links for t in left for r in good[s]['rows'] if r.fields['txn_id'] == t and r.fields['invoice_id'] != links[s][t].fields['invoice_id']]
    if split:                                        # one entry shared between bills is outside what these rules can decide
        conflict += [r for s in links for r in good[s]['rows'] if r.fields['txn_id'] in {x.fields['txn_id'] for x in split}]
        return done(needs='conflict')
    bills = [{t: rows[t].fields['invoice_id'] for t in left} for rows in links.values()]
    if any(b != bills[0] for b in bills):
        conflict += [rows[t] for rows in links.values() for t in left]
        return done(needs='conflict')
    register = links.get('INVOICES')
    duties = {t: register[t].fields['obligation_id'] if register else bills[0][t] for t in left}
    proof = [rows[t] for rows in links.values() for t in left]
    decisive += proof
    groups = defaultdict(list)
    for txn, duty in duties.items():
        groups[duty].append(txn)
    # Only what remains above one full payment of a duty can be a refund to review.
    extra = sum(max(0, sum(amount - returned[t] for t in txns) - amount) for txns in groups.values())
    out.update(duties=duties, two_sources=len(links) == 2)
    if any(len(txns) > 1 for txns in groups.values()):
        reject('TWO_OBLIGATIONS', proof, 'Các bút toán cùng trả cho một nghĩa vụ.')
        return done(verdict='DOUBLE_CHARGE', review_refund_vnd=extra)
    reject('DOUBLE_CHARGE', proof, 'Mỗi bút toán trả cho một nghĩa vụ riêng.')
    return done(verdict='TWO_OBLIGATIONS', review_refund_vnd=0)


def provisional(complaint: Complaint, result: dict, seen: list[dict]) -> str | None:
    """What keeps an answer from being final: one source for links or charges, or a reference nobody knows. Nothing in one table can show that the table itself is wrong."""
    if result['verdict'] and result['foreign']:
        return 'reference'
    if result['verdict'] in LINKED:
        return None if result['two_sources'] else 'links'
    if result['verdict'] == 'NOTICE_REPEATED':          # a fresh ledger that lost a line looks exactly like one charge
        sources = sum(o['status'] == OK and SOURCES[o['source']].answers == 'charges' for o in seen)
        return None if sources > 1 else 'charges'       # the same receipt sent twice proves nothing
    return None


COULD_CHANGE = {
    'NOTICE_REPEATED': 'Sổ giao dịch được bổ sung một bút toán thứ hai.',
    'DOUBLE_CHARGE': 'Có giao dịch hoàn mới, hoặc bảng phân bổ được đính chính sang hóa đơn khác.',
    'TWO_OBLIGATIONS': 'Bảng phân bổ bị đính chính, hoặc hai hóa đơn thật ra cùng một nghĩa vụ.',
    'REVERSED': 'Giao dịch hoàn bị hủy hoặc bị trả lại.',
}
_NEEDS = {'charges': 'số lần thu', 'reversal': 'trạng thái hoàn, đảo', 'links': 'mỗi bút toán trả cho hóa đơn nào'}


def _missing(complaint: Complaint, result: dict, seen: list[dict]) -> list[dict]:
    if result['verdict'] or result['needs'] is None:
        return []
    clash = result['needs'] == 'conflict'
    needs = result['needs'] if not clash else 'links' if result['charged_times'] is not None else 'charges'
    month = f'{complaint.period[5:]}/{complaint.period[:4]}'
    tried = {o['source']: o['status'] for o in seen}
    because = {STALE: 'bản đang có thuộc kỳ khác', LAGGING: 'chưa cập nhật tới thời điểm giao dịch', EMPTY: 'thiếu dòng của giao dịch này',
               UNAVAILABLE: 'chưa có', None: 'chưa đọc', OK: 'đang mâu thuẫn, cần bên cung cấp xác nhận lại'}
    return [dict(source=name, title=s.title, provider=s.provider, status=tried.get(name),
                 ask=f'{s.title} kỳ {month} để xác định {_NEEDS[s.answers]}', why=because.get(tried.get(name), 'chưa dùng được'))
            for name, s in SOURCES.items() if s.answers == needs]


# ------------------------------------------------------------------------------------------------------- choosing
def rank(complaint: Complaint, result: dict, seen: list[dict], memory: Memory, lessons: Iterable[Lesson] = (),
         *, everything: bool = False) -> list[dict]:
    """Unread sources that can still help, best first: chance to be usable x explanations it separates / cost."""
    read, chance = {o['source'] for o in seen}, memory.chance(complaint, result['open'])
    p = lambda *names: sum(chance.get(n, 0) for n in names)
    gain = dict(charges=p('NOTICE_REPEATED') * (1 - p('NOTICE_REPEATED')), reversal=p('REVERSED') * (1 - p('REVERSED')),
                links=p('DOUBLE_CHARGE') * p('TWO_OBLIGATIONS'))
    ask = ('charges',) if result['charged_times'] is None else ('reversal', 'links')
    out = []
    for name, spec in SOURCES.items():
        if name in read or (spec.answers not in ask and not (everything and result['charged_times'] is not None)):
            continue
        # The question is already answered by a usable source, unless a second one was asked for.
        if not everything and spec.answers != result['needs'] and any(o['status'] == OK and SOURCES[o['source']].answers == spec.answers for o in seen):
            continue
        rate = memory.rate(complaint, name)
        lesson = next((x for x in lessons if x.first == name and x.fits(complaint)), None)
        out.append(dict(source=name, title=spec.title, cost=spec.cost, minutes=spec.minutes, usable=round(rate, 3),
                        score=rate * max(gain[spec.answers], .01) / spec.cost, lesson_id=lesson and lesson.lesson_id))
    taught = {SOURCES[r['source']].answers for r in out if r['lesson_id']}
    best = {a: max(r['score'] for r in out if SOURCES[r['source']].answers == a) for a in taught}
    for r in out:
        if r['lesson_id']:                           # a lesson reorders substitutes, it never jumps to another question
            r['score'] = best[SOURCES[r['source']].answers] * 1.001
    return sorted(out, key=lambda r: (-r['score'], r['cost'], r['source']))


def _why(row: dict, answers: str) -> str:
    text = f'Để biết {_NEEDS[answers]}. Khả năng dùng được khoảng {round(row["usable"] * 100)}%, chi phí {row["cost"]} đơn vị'
    return text + (', theo bài học đã duyệt.' if row['lesson_id'] else '.')


def _from_letter(complaint: Complaint, seen: list[dict], finding: Mapping, charged: tuple[str, ...]) -> list[dict] | None:
    """What an accepted letter says, put where the missing or disputed tables would have been. The rules then judge it like any record."""
    about, key = finding['about'], finding['letter']
    make = lambda kind, txn, **f: Row(complaint.merchant_id, kind, f'thu/{key}/{txn}', dict(f, txn_id=txn), f'thư {key}', finding['at'])
    if about == 'charges':
        times = [at for _, at, _ in complaint.notices]
        rows = [make('mei_ledger', t, account=complaint.account, amount_vnd=complaint.amount_vnd, at=at, status='completed') for t, at in zip(finding['txns'], times)]
        rows, name = rows[:1] if finding['value'] == 'one' else rows, 'LEDGER'
    elif about == 'reversal':
        name, rows = 'REVERSALS', [make('mei_reversals', t, amount_vnd=complaint.amount_vnd) for t in finding['txns'] if finding['value'] == 'returned']
        if any(t not in charged for t in (finding['txns'] if rows else ())):
            return None
    elif len(charged) != 2:
        return None                                  # "both" says nothing certain about three entries
    else:
        name, same = 'ALLOCATION', finding['value'] == 'same'
        rows = [make('mei_allocation', t, invoice_id='theo thư, khoản 1' if same else f'theo thư, khoản {i}', period=complaint.period) for i, t in enumerate(charged, 1)]
    kept = [o if SOURCES[o['source']].answers != about else dict(o, status='DISPUTED', rows=[]) for o in seen if o['source'] != name]
    return [*kept, dict(source=name, status=OK, rows=rows, state_ids=[], letter=key)]


def _against(result: Mapping, findings: Mapping[str, Mapping]) -> list[str]:
    """Questions on which an accepted letter contradicts an answer the tables gave."""
    verdict, says = result['verdict'], {k: f['value'] for k, f in findings.items()}
    return [k for k, clash in (('charges', says.get('charges') == ('two' if verdict == 'NOTICE_REPEATED' else 'one')),
                               ('reversal', says.get('reversal') == ('not_returned' if verdict == 'REVERSED' else 'returned') and verdict != 'NOTICE_REPEATED'),
                               ('links', verdict in LINKED and says.get('links') == ('different' if verdict == 'DOUBLE_CHARGE' else 'same'))) if verdict and clash]


Chooser = Callable[[Complaint, dict, list], str | None]


def investigate(index: Index, complaint: Complaint, memory: Memory, *, lessons: Iterable[Lesson] = (), budget: int = BUDGET,
                cross_check: bool = False, order: tuple[str, ...] | None = None, read_all: bool = False, limit: int | None = None,
                graph: Graph | None = None, known: Mapping[str, str] | None = None, second_from: int | None = None,
                doubt_from: float | None = None, says: str | None = None, opened: Mapping[str, str] | None = None,
                findings: Mapping[str, Mapping] | None = None, prerequisites_only: bool = False) -> dict:
    """Read, judge and stop. ``known`` names sources already known to be unusable, with their status: not read, not paid for.

    ``second_from`` and ``doubt_from`` ask for a second source when the amount or the learned doubt is high. ``says`` is what the
    customer confirmed to have bought, ONE or TWO. It can raise the doubt and is never evidence.

    ``opened`` names tables another case of the same batch already opened, and that case. They are read as usual and cost nothing again.
    It never changes the order or the standard of proof.

    ``findings`` are accepted claims from letters, by question. They are used only where the tables leave the question open or in conflict,
    and make the answer provisional. Where the tables answered, a letter that disagrees marks the answer as disputed and changes nothing.

    ``order`` and ``read_all`` give the comparison habits the same rules and the same budget."""
    if graph is not None:
        graph.start((complaint.merchant_id, complaint.case_id, 'MEI'))
    seen = [dict(source=s, status=status, rows=[], state_ids=[]) for s, status in (known or {}).items()]
    steps, cost, minutes, lessons, second, opened = [], 0, 0, tuple(lessons), None, opened or {}

    def conclude() -> dict:
        nonlocal second
        out = judge(complaint, seen, cross_check=cross_check)
        if cross_check or out['verdict'] not in LINKED or out['two_sources']:
            return out
        source = next(o['source'] for o in seen if o['status'] == OK and SOURCES[o['source']].answers == 'links')
        doubt = memory.doubt(complaint, out['verdict'], source, says) if doubt_from is not None else None
        large = second_from is not None and complaint.amount_vnd >= second_from
        if not large and (doubt is None or doubt < doubt_from):
            return out
        second = second or dict(reason='AMOUNT' if large else 'DOUBT', after=source, doubt=doubt and round(doubt, 3), slips=list(memory.slips.get((complaint.partner_id, source), (0, 0))),
                                says=says if says and says != {'DOUBLE_CHARGE': 'ONE', 'TWO_OBLIGATIONS': 'TWO'}[out['verdict']] else None)
        return judge(complaint, seen, cross_check=True)

    def candidates():
        choices = rank(complaint, result, seen, memory, lessons, everything=read_all)
        # A downstream table cannot replace a missing prerequisite. Keep exhaustive,
        # dispute and letter workflows unchanged. Opt in only for decision triage.
        if prerequisites_only and not read_all and not findings and result['needs'] in ('charges', 'reversal', 'links'):
            # Preserve the learned order while the prerequisite can still be read.
            # Only stop when the remaining reads cannot answer this question.
            if not any(SOURCES[o['source']].answers == result['needs'] for o in choices):
                return []
        return choices

    result, letters, used = conclude(), dict(findings or {}), []
    while True:
        if result['needs'] == 'reversal' and result['conflicting_ids']:
            # A letter cannot resolve conflicting amounts on the refund ledger.
            stop = 'CONFLICT'
            break
        options = candidates()
        settled = result['verdict'] is not None or result['needs'] == 'conflict'
        ask = result['needs'] if result['needs'] != 'conflict' else 'links' if result['charged_times'] is not None else 'charges'
        if result['verdict'] is None and ask in letters and (result['needs'] == 'conflict' or not options):
            finding = letters.pop(ask)
            if told := _from_letter(complaint, seen, finding, result['txns']):
                seen = told
                used.append(finding)
                result = conclude()
            continue
        if settled and not (read_all and options):
            stop = 'CONFLICT' if result['needs'] == 'conflict' else 'ENOUGH_EVIDENCE'
            break
        if not options:
            stop = 'NO_SOURCE_LEFT'
            break
        if order:
            options.sort(key=lambda o: order.index(o['source']))
        affordable = [o for o in options if cost + (0 if o['source'] in opened else o['cost']) <= budget]
        if not affordable:
            stop = 'BUDGET_EXHAUSTED'
            break
        if limit is not None and len(steps) >= limit:
            stop = 'WAITING'
            break
        pick = affordable[0]
        shared = opened.get(pick['source'])
        if shared:
            pick = dict(pick, cost=0, minutes=0)
        found = observe(index, complaint, pick['source'], result['txns'], graph)
        seen.append(found)
        cost, minutes = cost + pick['cost'], minutes + pick['minutes']
        result = conclude()
        steps.append(dict(source=pick['source'], title=pick['title'], status=found['status'], cost=pick['cost'], minutes=pick['minutes'],
                          why=f'Sổ đã mở cho ca {shared}, dùng lại nên không tốn thêm.' if shared else 'Theo thứ tự cố định.' if order else _why(pick, SOURCES[pick['source']].answers), usable=pick['usable'],
                          lesson_id=pick['lesson_id'], row_ids=_ids(found['rows']) if found['status'] == OK else [], state_ids=found['state_ids'],
                          open_after=result['open'], **(dict(shared_from=shared) if shared else {})))
    result = dict(result, missing=_missing(complaint, result, seen), could_change=COULD_CHANGE.get(result['verdict']),
                  provisional=provisional(complaint, result, seen))
    disputed = _against(result, letters)
    if result['verdict'] and (used or disputed):
        result['provisional'] = 'disputed' if disputed else 'letter'
    left = []
    if stop in ('WAITING', 'BUDGET_EXHAUSTED'):
        left = candidates() if prerequisites_only and not read_all else rank(complaint, result, seen, memory, lessons)
    return dict(result=result, steps=steps, second=second, cost=cost, minutes=minutes, stop_reason=stop, next=left[0] if left else None,
                as_of=index.as_of, **(dict(letters_used=used, disputed=[letters[k] for k in disputed]) if findings else {}))
