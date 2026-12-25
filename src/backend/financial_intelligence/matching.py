"""S01 Evidence & matching (C02 §4 S01, L3 l3-core-design.md §4).

Builds one merchant-scoped index over the snapshot, resolves links on exact
non-null keys only, classifies every bank line by structural relations
(end-to-end id, counterparty vs the merchant's own bank / legal name /
contracted providers) and records the allocation ledger.

Nothing here reads description wording to decide a label: free text is used
only through the reference tokens C01 extracted, and only to *confirm* a
candidate that already satisfies structural constraints.
"""
from __future__ import annotations

import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from backend.data_integration.models import NormalizedDataSnapshot, Record

from .context import EngineConfig
from .model import Allocation, BankLineClass, Link, Ref
from .named_transfers import match_named, named_orders

CAPTURE_OK = frozenset({"success", "collected_by_carrier"})


def norm_name(s: str | None) -> str:
    """Upper-case, diacritics removed, single spaces (Vietnamese đ/Đ folded to D)."""
    if not s:
        return ""
    s = s.replace("đ", "d").replace("Đ", "D")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return " ".join(s.upper().split())


def r(rec: Record) -> Ref:
    return Ref(rec.collection, rec.key)


@dataclass
class Ambiguity:
    kind: str                 # ambiguous_match
    target: str               # ref string of the thing that could not be matched
    discriminator: str
    candidates: tuple[str, ...]


@dataclass
class MatchIndex:
    merchant_id: str
    merchant: Record | None
    orders: dict[str, Record]
    order_by_ref: dict[str, str]
    payments: dict[str, Record]
    pay_order: dict[str, str | None] = field(default_factory=dict)           # payment_id -> resolved order
    pay_conflict: dict[str, tuple[str, str]] = field(default_factory=dict)   # payment_id -> (oms order, gateway order)
    pays_by_order: dict[str, list[Record]] = field(default_factory=lambda: defaultdict(list))
    pay_by_txn: dict[tuple[str, str], Record] = field(default_factory=dict)
    payment_alias: dict[str, str] = field(default_factory=dict)
    money_conflicts: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    settlements: dict[str, Record] = field(default_factory=dict)
    settlement_bank: dict[str, Record] = field(default_factory=dict)        # last linked movement, for date lookups
    bank_by_settlement: dict[str, list[Record]] = field(default_factory=dict)
    lines_by_settlement: dict[str, list[Record]] = field(default_factory=lambda: defaultdict(list))
    netted_settlements: set[str] = field(default_factory=set)
    unbalanced_settlements: set[str] = field(default_factory=set)
    ambiguous_settlements: set[str] = field(default_factory=set)
    line_order: dict[str, str | None] = field(default_factory=dict)          # line_id -> order
    lines_by_order: dict[str, list[Record]] = field(default_factory=lambda: defaultdict(list))
    lines_by_payment: dict[str, list[Record]] = field(default_factory=lambda: defaultdict(list))
    period_lines: list[Record] = field(default_factory=list)
    bank_lines: dict[str, Record] = field(default_factory=dict)
    bank_class: dict[str, BankLineClass] = field(default_factory=dict)
    bank_order: dict[str, str] = field(default_factory=dict)                 # statement_line_id -> order (transfer / provider debit)
    bank_payment: dict[str, str] = field(default_factory=dict)               # statement_line_id -> payment (transfer)
    bank_split: dict[str, dict[str, int]] = field(default_factory=dict)      # statement_line_id -> payment -> its part of a shared credit
    surplus: dict[str, int] = field(default_factory=dict)                    # statement_line_id -> money above its order, left unapplied
    debits_by_order: dict[str, list[Record]] = field(default_factory=lambda: defaultdict(list))
    transfers_by_order: dict[str, list[Record]] = field(default_factory=lambda: defaultdict(list))
    refunds_by_order: dict[str, list[Record]] = field(default_factory=lambda: defaultdict(list))
    shipments_by_order: dict[str, list[Record]] = field(default_factory=lambda: defaultdict(list))
    ar_by_order: dict[str, Record] = field(default_factory=dict)
    journal_by_order: dict[str, list[Record]] = field(default_factory=lambda: defaultdict(list))
    cash_days: dict[date, Record] = field(default_factory=dict)
    links: list[Link] = field(default_factory=list)
    allocations: list[Allocation] = field(default_factory=list)
    ambiguities: list[Ambiguity] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ helpers
    def paid_by(self) -> dict[str, str]:
        """payment_id -> statement_line_id. The first credit when several paid one transfer."""
        pairs = [(pid, line) for line, pid in sorted(self.bank_payment.items(), reverse=True)]
        return dict(pairs + [(pid, line) for line, parts in sorted(self.bank_split.items(), reverse=True) for pid in parts])

    def pays_for(self, line: str) -> frozenset[str]:
        return frozenset(self.bank_split.get(line) or filter(None, [self.bank_payment.get(line)]))

    def captures(self, order_id: str) -> list[Record]:
        return sorted(self.pays_by_order.get(order_id, ()), key=_pay_sort)

    def settled(self, line: Record) -> bool:
        """Components can be compared once there is a bank movement or documented zero netting."""
        sid = line.get("settlement_id")
        return sid in self.bank_by_settlement or sid in self.netted_settlements

    def sole_order(self, sid: str) -> str | None:
        targets = {self.line_order[row.key] for row in self.lines_by_settlement[sid]}
        return next(iter(targets)) if len(targets) == 1 else None

    def settlement_amounts(self, sid: str) -> tuple[int | None, int | None, int | None]:
        lines = self.lines_by_settlement.get(sid)
        bank = self.bank_by_settlement.get(sid)
        return (sum(line.get("amount_vnd") for line in lines) if lines else None,
                self.settlements[sid].get("net_vnd"),
                sum(row.get("amount_vnd") for row in bank) if bank else None)


def _pay_sort(p: Record):
    t = p.get("completed_at") or p.get("initiated_at")
    return (t.isoformat() if t else "", p.key)


def _mine(rec: Record, mid: str) -> bool:
    return rec.merchant_id == mid


def _index_transactions(ix: MatchIndex) -> None:
    """One provider transaction may have multiple notification IDs. Preserve source links."""
    grouped = defaultdict(list)
    for p in ix.payments.values():
        if p.get("provider_code") and p.get("provider_txn_id"):
            grouped[p.get("provider_code"), p.get("provider_txn_id")].append(p)
    for key, rows in sorted(grouped.items()):
        # An earlier pending notification can be superseded by a terminal state.
        terminal = [p for p in rows if p.get("status") not in {"pending", "held"}] or rows
        first = min(terminal, key=_pay_sort)
        signatures = {(ix.pay_order[p.key], p.get("method_code"), p.get("amount_vnd")) for p in rows}
        if len(signatures) > 1 or len({p.get("status") for p in terminal}) > 1:
            for p in rows:
                if oid := ix.pay_order[p.key]:
                    ix.money_conflicts[oid].update(str(r(row)) for row in rows)
            continue
        ix.pay_by_txn[key] = first
        for p in rows:
            if p != first:
                ix.payment_alias[p.key] = first.key
                ix.links.append(Link("payment->payment", r(p), r(first), "provider transaction", "MT-REPLAY-01"))
    if ix.payment_alias:
        for oid, rows in ix.pays_by_order.items():
            ix.pays_by_order[oid] = [p for p in rows if p.key not in ix.payment_alias]
        ix.links = [link for link in ix.links if not (link.relation == "payment->order"
                    and link.status == "confirmed" and link.source.key in ix.payment_alias)]


def _index_refunds(ix: MatchIndex, snapshot: NormalizedDataSnapshot) -> None:
    """Bind by capture first. Replayed provider refund IDs count once across this merchant."""
    grouped = defaultdict(list)
    for rf in snapshot.records("refunds"):
        if not _mine(rf, ix.merchant_id):
            continue
        pid = rf.get("payment_id")
        pid = ix.payment_alias.get(pid, pid)
        payment = ix.payments.get(pid)
        oid = ix.pay_order.get(pid)
        claimed = rf.get("order_id")
        ref = rf.get("provider_refund_id")
        if (not oid or (claimed and claimed != oid) or not ref or not payment.get("provider_code")
                or payment.get("status") not in CAPTURE_OK):
            for target in {oid, claimed} & ix.orders.keys():
                ix.money_conflicts[target].add(str(r(rf)))
            continue
        grouped[payment.get("provider_code"), ref].append((payment, rf))
    for _, rows in sorted(grouped.items()):
        terminal = [(p, rf) for p, rf in rows if rf.get("status") != "pending"] or rows
        payment, refund = min(terminal, key=lambda pair: pair[1].key)
        if (len({(p.key, rf.get("amount_vnd")) for p, rf in rows}) > 1
                or len({(rf.get("status"), rf.get("completed_at")) for _, rf in terminal}) > 1):
            for p, _ in rows:
                ix.money_conflicts[ix.pay_order[p.key]].update(str(r(rf)) for _, rf in rows)
            continue
        ix.refunds_by_order[ix.pay_order[payment.key]].append(refund)
        ix.links.append(Link("refund->payment", r(refund), r(payment), "payment_id", "MT-RF-01"))
        for _, row in rows:
            if row != refund:
                ix.links.append(Link("refund->refund", r(row), r(refund), "provider refund", "MT-REPLAY-02"))


def build_index(snapshot: NormalizedDataSnapshot, contracted_providers: frozenset[str],
                config: EngineConfig, assumed: Mapping[str, str] | None = None) -> MatchIndex:
    """``assumed`` pairs credits with transfers for a what-if run. A published release never passes it."""
    mid = snapshot.merchant_id
    merchants = [m for m in snapshot.records("merchants") if _mine(m, mid)]
    orders = {o.key: o for o in snapshot.records("sales_orders") if _mine(o, mid)}
    ix = MatchIndex(mid, merchants[0] if merchants else None, orders, {},
                    {p.key: p for p in snapshot.records("payments") if _mine(p, mid)})

    # 1. channel_order_ref -> order (exact, non-null; duplicated refs are ambiguous, never guessed)
    seen: dict[str, list[str]] = defaultdict(list)
    for o in orders.values():
        ref = o.get("channel_order_ref")
        if ref:
            seen[ref].append(o.key)
    for ref, oids in seen.items():
        if len(oids) == 1:
            ix.order_by_ref[ref] = oids[0]
        else:
            ix.ambiguities.append(Ambiguity("ambiguous_match", f"channel_order_ref:{ref}", "duplicate channel ref",
                                            tuple(f"sales_orders:{o}" for o in sorted(oids))))

    # 2. payment -> order (gateway ref wins when configured; conflict recorded as evidence)
    for p in sorted(ix.payments.values(), key=lambda x: x.key):
        oms = p.get("order_id") if p.get("order_id") in orders else None
        gw_ref = p.get("provider_order_ref")
        gw = ix.order_by_ref.get(gw_ref) if gw_ref else None
        if gw and config.gateway_ref_precedence:
            target, basis, rule = gw, f"provider_order_ref={gw_ref}", "MT-REF-01"
        elif oms:
            target, basis, rule = oms, "order_id", "MT-OMS-01"
        else:
            target, basis, rule = gw, f"provider_order_ref={gw_ref}", "MT-REF-01"
        ix.pay_order[p.key] = target
        if target:
            ix.pays_by_order[target].append(p)
            ix.links.append(Link("payment->order", r(p), Ref("sales_orders", target), basis, rule))
        if gw and oms and gw != oms:
            ix.pay_conflict[p.key] = (oms, gw)
            ix.links.append(Link("payment->order", r(p), Ref("sales_orders", oms), "order_id", "MT-REF-02", "conflict"))
    _index_transactions(ix)

    # 3. settlement lines -> payment / order; adjustment without order ref -> period
    ix.settlements = {s.key: s for s in snapshot.records("settlements") if _mine(s, mid)}
    for line in sorted((x for x in snapshot.records("settlement_lines") if _mine(x, mid)), key=lambda x: x.key):
        ix.lines_by_settlement[line.get("settlement_id")].append(line)
        txn, ref = line.get("provider_txn_id"), line.get("channel_order_ref")
        pay = ix.pay_by_txn.get((line.get("provider_code"), txn)) if txn else None
        by_pay = ix.pay_order.get(pay.key) if pay else None
        by_ref = ix.order_by_ref.get(ref) if ref else None
        if pay:
            ix.lines_by_payment[pay.key].append(line)
            ix.links.append(Link("line->payment", r(line), r(pay), f"provider_txn_id={txn}", "MT-TXN-01"))
        target = by_pay or by_ref
        if by_pay and by_ref and by_pay != by_ref:
            ix.links.append(Link("line->order", r(line), Ref("sales_orders", by_ref), f"channel_order_ref={ref}",
                                 "MT-LREF-01", "conflict"))
        if target:
            ix.line_order[line.key] = target
            ix.lines_by_order[target].append(line)
            ix.links.append(Link("line->order", r(line), Ref("sales_orders", target),
                                 "provider_txn_id" if by_pay else f"channel_order_ref={ref}", "MT-LINE-01"))
        else:
            ix.line_order[line.key] = None
            ix.period_lines.append(line)
            if txn or ref:
                ix.ambiguities.append(Ambiguity("ambiguous_match", f"settlement_lines:{line.key}",
                                                "line reference resolves to no order", ()))

    # 4. bank lines: settlement header -> payout by end-to-end id
    ix.bank_lines = {b.key: b for b in snapshot.records("bank_statement") if _mine(b, mid)}
    e2e: dict[str, list[Record]] = defaultdict(list)
    for b in ix.bank_lines.values():
        if b.get("end_to_end_id"):
            e2e[b.get("end_to_end_id")].append(b)
    headers = defaultdict(list)
    for s in ix.settlements.values():
        if ref := s.get("bank_reference"):
            headers[ref].append(s.key)
    for s in sorted(ix.settlements.values(), key=lambda x: x.key):
        ref = s.get("bank_reference")
        hits = sorted(e2e.get(ref, ()), key=lambda b: (b.get("booking_date") or date.min, b.key))
        if hits and payout_conflict(s, hits, len(headers[ref])):
            ix.ambiguous_settlements.add(s.key)
            ix.ambiguities.append(Ambiguity("ambiguous_match", f"settlements:{s.key}",
                                            "bank reference shared by batches or conflicting account",
                                            tuple(str(r(h)) for h in hits)))
            continue
        if hits:
            ix.bank_by_settlement[s.key] = hits
            ix.settlement_bank[s.key] = hits[-1]
            for bank in hits:
                ix.links.append(Link("settlement->bank", r(s), r(bank), f"end_to_end_id={ref}", "MT-E2E-01"))
        lines, header, bank_total = ix.settlement_amounts(s.key)
        if not ref and lines == header == 0 and s.get("status") == "paid":
            ix.netted_settlements.add(s.key)
        if batch_gaps(lines, header, bank_total):
            ix.unbalanced_settlements.add(s.key)

    _classify_bank(ix, contracted_providers)
    _match_transfers(ix, config, assumed or {})
    _match_provider_debits(ix)

    # 5. other per-order evidence
    _index_refunds(ix, snapshot)
    for sh in snapshot.records("cod_shipments"):
        if _mine(sh, mid) and sh.get("order_id") in orders:
            ix.shipments_by_order[sh.get("order_id")].append(sh)
    for a in snapshot.records("ar_subledger"):
        if _mine(a, mid) and a.get("order_id") in orders:
            ix.ar_by_order[a.get("order_id")] = a
    for line in snapshot.records("gl_journal"):
        if _mine(line, mid) and line.get("order_id") in orders:
            ix.journal_by_order[line.get("order_id")].append(line)
    for c in snapshot.records("cash_drawer_daily"):
        if _mine(c, mid):
            ix.cash_days[c.get("business_date")] = c

    _allocate(ix)
    return ix


# ---------------------------------------------------------------------- bank classification
def _classify_bank(ix: MatchIndex, contracted_providers: frozenset[str]) -> None:
    payout_lines = {b.key: s for s, rows in ix.bank_by_settlement.items() for b in rows}
    m = ix.merchant
    own_bank = norm_name(m.get("bank_name")) if m else ""
    own_names = {norm_name(m.get("legal_name")), norm_name(m.get("bank_account_name"))} - {""} if m else set()
    providers = {norm_name(p) for p in contracted_providers}
    for b in sorted(ix.bank_lines.values(), key=lambda x: x.key):
        amt = b.get("amount_vnd") or 0
        cp = norm_name(b.get("counterparty"))
        line_bank = norm_name(b.get("bank_name"))
        if b.key in payout_lines:
            sid = payout_lines[b.key]
            reversal = amt < 0 and any(row.get("amount_vnd") > 0 for row in ix.bank_by_settlement[sid])
            label, rule = ("provider_debit", "BK-REVERSAL") if reversal else ("payout", "BK-PAYOUT")
            basis, sales = f"end_to_end_id->settlements:{sid}", True
        elif cp and cp in {own_bank, line_bank} - {""}:
            label, basis, rule, sales = ("bank_interest" if amt > 0 else "bank_fee"), "counterparty=account bank", \
                "BK-BANK", False
        elif cp and cp in own_names:
            label, basis, rule, sales = "owner_funding", "counterparty=merchant legal/account name", "BK-OWNER", False
        elif cp and cp in providers and amt < 0:
            label, basis, rule, sales = "provider_debit", "counterparty=contracted provider", "BK-PROVIDER", True
        elif amt > 0:
            label, basis, rule, sales = "customer_transfer", "unidentified incoming credit", "BK-CREDIT", True
        else:
            label, basis, rule, sales = "unclassified_debit", "outgoing debit with no known relation", "BK-DEBIT", False
        ix.bank_class[b.key] = BankLineClass(r(b), label, basis, rule, amt, sales)


# ---------------------------------------------------------------------- R04, shared with the investigation trial
@dataclass(frozen=True)
class TransferMatch:
    credit: Record
    payment: Record | None                    # set only when the pair is unique in both directions
    contested: Record | None = None           # the side that has several candidates
    candidates: tuple[Record, ...] = ()
    named: bool = False                       # payer name equal; it can only narrow existing candidates


def transfer_credits(ix: MatchIndex) -> list[Record]:
    return [ix.bank_lines[k] for k, c in ix.bank_class.items() if c.label == "customer_transfer"]


def transfer_block(ix: MatchIndex, p: Record) -> str | None:
    """Why a payment cannot take a direct bank credit; None while the transfer is still open."""
    if p.get("method_code") != "TRANSFER":
        return "not_direct_transfer"
    if p.get("status") in CAPTURE_OK:
        return "payment_captured"
    if ix.lines_by_payment.get(p.key):
        return "settled_by_partner"
    return None if p.get("amount_vnd") else "no_amount"


def open_transfers(ix: MatchIndex) -> list[Record]:
    return [p for p in ix.payments.values() if transfer_block(ix, p) is None]


def transfer_gaps(b: Record, p: Record, window_days: int) -> tuple[str, ...]:
    """R04 constraints this credit fails for this transfer. Tolerance is 0 VND, the window is D..D+window_days."""
    start = p.get("initiated_at").date()
    return (*(() if b.get("amount_vnd") == p.get("amount_vnd") else ("amount_differs",)),
            *(() if start <= b.get("booking_date") <= start + timedelta(days=window_days) else ("outside_window",)))


def _same_payer(b: Record, p: Record) -> bool:
    return bool(norm_name(b.get("counterparty"))) and norm_name(b.get("counterparty")) == norm_name(p.get("payer_name"))


# What banks print when they do not know the sender. It names nobody, so it contradicts nobody.
_NO_NAME = frozenset("chuyen khoan tien ck ct khach hang le vang lai thanh toan tt napas ibft".split())


def _other_payer(b: Record, p: Record) -> bool:
    """Both sides name somebody and the names differ. The amount alone must not book one person's money to another."""
    sender = set(norm_name(b.get("counterparty")).casefold().split()) - _NO_NAME
    return bool(sender and norm_name(p.get("payer_name"))) and not _same_payer(b, p)


def resolve_transfers(credits: list[Record], pays: list[Record], window_days: int) -> list[TransferMatch]:
    """Decide every credit that has a candidate: matched one-to-one, or contested and left unallocated."""
    by_credit, by_payment = defaultdict(list), defaultdict(list)
    for b in credits:
        for p in pays:
            if not transfer_gaps(b, p, window_days):
                by_credit[b.key].append(p)
                by_payment[p.key].append(b)
    out = []
    for b in sorted(credits, key=lambda x: x.key):
        found = by_credit.get(b.key)
        if not found:
            continue
        cs = [p for p in found if _same_payer(b, p)] if len(found) > 1 else [p for p in found if not _other_payer(b, p)]
        if len(cs) != 1:
            out.append(TransferMatch(b, None, b, tuple(found)))
            continue
        p = cs[0]
        back = by_payment[p.key]
        if len(back) > 1:
            back = [x for x in back if _same_payer(x, p)]
        if len(back) != 1 or back[0].key != b.key:
            out.append(TransferMatch(b, None, p, tuple(by_payment[p.key])))
            continue
        out.append(TransferMatch(b, p, named=_same_payer(b, p)))
    return out


def payout_conflict(settlement: Record, credits: list[Record], headers_sharing_ref: int) -> str | None:
    """Why credits carrying a batch reference still cannot be tied to that batch."""
    if headers_sharing_ref != 1:
        return "reference_shared"
    account = settlement.get("bank_account_no")
    return "wrong_account" if account and any(b.get("account_no") and b.get("account_no") != account
                                              for b in credits) else None


def batch_gaps(lines: int | None, header: int | None, bank: int | None) -> dict[str, int]:
    """Signed differences against the batch header; both totals must agree exactly."""
    return {} if header is None else {name: total - header for name, total in (("lines", lines), ("bank", bank))
                                      if total is not None and total != header}


def _match_transfers(ix: MatchIndex, config: EngineConfig, assumed: Mapping[str, str]) -> None:
    """Incoming credits -> pending TRANSFER payments by hard constraints; payer name discriminates."""
    for credit, payment in sorted(assumed.items()):
        b, p = ix.bank_lines[credit], ix.payments[payment]
        ix.bank_payment[credit] = payment
        ix.links.append(Link("bank->payment", r(b), r(p), "assumed for a what-if run", "MT-WHATIF"))
        if oid := ix.pay_order.get(payment):
            ix.bank_order[credit] = oid
            ix.transfers_by_order[oid].append(b)
    taken = set(assumed.values())
    if config.named_transfers:
        _match_named(ix, [b for b in transfer_credits(ix) if b.key not in assumed],
                     [p for p in open_transfers(ix) if p.key not in taken], config)
        taken = taken | set(ix.paid_by())
    for m in resolve_transfers([b for b in transfer_credits(ix) if b.key not in ix.bank_payment],
                               [p for p in open_transfers(ix) if p.key not in taken], config.transfer_window_days):
        b, p = m.credit, m.payment
        if config.named_transfers and p is not None and (names := named_orders(ix, b)) and ix.pay_order.get(p.key) not in names:
            ix.ambiguities.append(Ambiguity("ambiguous_match", str(r(b)), "the amount fits one payment, but the text names another order",
                                            (str(r(p)), *(f"sales_orders:{oid}" for oid in sorted(names)))))
            continue
        if p is None:
            found, reason = (("payments", "amount+date window match several payments" if len(m.candidates) > 1 else
                              "amount and date fit one payment, but the payer name differs") if m.contested is b else
                             ("bank_statement", "several credits satisfy the payment constraints"))
            ix.ambiguities.append(Ambiguity("ambiguous_match", str(r(m.contested)), reason,
                                            tuple(f"{found}:{x.key}" for x in m.candidates)))
            continue
        oid = ix.pay_order.get(p.key)
        ix.bank_payment[b.key] = p.key
        basis = "amount=payment, booking within window" + (", payer name equal" if m.named else "")
        ix.links.append(Link("bank->payment", r(b), r(p), basis, "MT-TRF-01"))
        if oid:
            ix.bank_order[b.key] = oid
            ix.transfers_by_order[oid].append(b)


def _match_named(ix: MatchIndex, credits: list[Record], pays: list[Record], config: EngineConfig) -> None:
    """Book each part of a credit to the order its text names. The surplus of a credit stays unapplied."""
    for found in match_named(ix, credits, pays, config, _same_payer):
        for b, p, amount in found.parts:
            oid = ix.pay_order[p.key]
            ix.bank_payment.setdefault(b.key, p.key)
            ix.bank_order.setdefault(b.key, oid)
            whole = amount == b.get("amount_vnd")
            if not whole:
                ix.bank_split.setdefault(b.key, {})[p.key] = amount
            # Same record and reference, only its part of the money: evidence keeps pointing at the real bank line.
            ix.transfers_by_order[oid].append(b if whole else replace(b, fields={**b.fields, "amount_vnd": amount}))
            ix.links.append(Link("bank->payment", r(b), r(p), "order code in the bank text, sums equal"
                                 + (", surplus kept apart" if found.surplus else ""), "MT-TRF-02"))
        if found.surplus:
            ix.surplus[found.surplus[0].key] = found.surplus[1]


def _match_provider_debits(ix: MatchIndex) -> None:
    """Provider debit -> order: explicit reference token equal to an in-scope ref + capture by that provider."""
    for k, c in sorted(ix.bank_class.items()):
        if c.label != "provider_debit" or c.rule_id == "BK-REVERSAL":
            continue
        b = ix.bank_lines[k]
        cp = norm_name(b.get("counterparty"))
        cands = []
        for tok in b.tokens:
            oid = ix.order_by_ref.get(tok) or ix.order_by_ref.get(tok.upper())
            if oid and any(norm_name(p.get("provider_code")) == cp and p.get("status") in CAPTURE_OK
                           for p in ix.pays_by_order.get(oid, ())):
                cands.append(oid)
        cands = sorted(set(cands))
        if len(cands) == 1:
            ix.bank_order[k] = cands[0]
            ix.debits_by_order[cands[0]].append(b)
            ix.links.append(Link("bank->order", r(b), Ref("sales_orders", cands[0]), "reference token + provider capture",
                                 "MT-DEBIT-01"))
        else:
            ix.ambiguities.append(Ambiguity("ambiguous_match", f"bank_statement:{k}",
                                            "provider debit without a unique order reference",
                                            tuple(f"sales_orders:{o}" for o in cands)))


def _allocate(ix: MatchIndex) -> None:
    """Allocation ledger; every bank line and every settlement line lands in exactly one allocation."""
    for sid, banks in sorted(ix.bank_by_settlement.items()):
        for b in banks:
            ix.allocations.append(Allocation("bank->settlement", r(b), Ref("settlements", sid), b.get("amount_vnd"), "AL-01"))
    for line in sorted((l for ls in ix.lines_by_order.values() for l in ls), key=lambda x: x.key):
        ix.allocations.append(Allocation("settlement->order", r(line), Ref("sales_orders", ix.line_order[line.key]),
                                         line.get("amount_vnd"), "AL-02"))
    for line in sorted(ix.period_lines, key=lambda x: x.key):
        ix.allocations.append(Allocation("settlement->period", r(line), None, line.get("amount_vnd"), "AL-03"))
    payout_keys = {b.key for banks in ix.bank_by_settlement.values() for b in banks}
    for k, b in sorted(ix.bank_lines.items()):
        if k in payout_keys:
            continue
        cls = ix.bank_class[k]
        if k in ix.bank_split:
            if k in ix.surplus:
                ix.allocations.append(Allocation("bank->unapplied", r(b), None, ix.surplus[k], "AL-05"))
            for pid, amount in sorted(ix.bank_split[k].items()):
                ix.allocations.append(Allocation("bank->order", r(b), Ref("sales_orders", ix.pay_order[pid]), amount, "AL-04"))
        elif k in ix.bank_order:
            ix.allocations.append(Allocation("bank->order", r(b), Ref("sales_orders", ix.bank_order[k]),
                                             b.get("amount_vnd"), "AL-04"))
        elif cls.is_sales:
            ix.allocations.append(Allocation("bank->unapplied", r(b), None, b.get("amount_vnd"), "AL-05"))
        else:
            ix.allocations.append(Allocation("bank->non_sales", r(b), None, b.get("amount_vnd"), "AL-06"))
