"""S03 Actuals: what was observed per order (C02 §4 S03). No judgement here."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from backend.data_integration.models import Record

from .matching import CAPTURE_OK, MatchIndex

COMPONENT_TYPES = ("sale", "platform_subsidy", "payment_fee", "commission", "withholding", "shipping_fee",
                   "penalty", "refund", "adjustment")


@dataclass
class OrderActuals:
    order_id: str
    captures: list[Record]
    ok_captures: list[Record]
    lines: list[Record]                          # all lines linked to the order
    received_lines: list[Record]                 # lines whose settlement header reached the bank
    pending_lines: list[Record]                  # lines on a settlement not (yet) seen in the bank
    components_by_payment: dict[str | None, dict[str, int]] = field(default_factory=dict)  # received only
    refunds_completed: list[Record] = field(default_factory=list)
    provider_debits: list[Record] = field(default_factory=list)
    transfer_credits: list[Record] = field(default_factory=list)
    shipments: list[Record] = field(default_factory=list)
    ar: Record | None = None
    attributed_receipt_vnd: int | None = None

    def components(self, exclude_payments: set[str] = frozenset()) -> dict[str, int]:
        out: dict[str, int] = defaultdict(int)
        for pid, comps in self.components_by_payment.items():
            if pid in exclude_payments:
                continue
            for k, v in comps.items():
                out[k] += v
        return dict(out)

    def received_for_payment(self, payment_id: str) -> int | None:
        comps = self.components_by_payment.get(payment_id)
        return sum(comps.values()) if comps else None


def order_actuals(ix: MatchIndex, order_id: str, money_evidence_usable: bool) -> OrderActuals:
    caps = ix.captures(order_id)
    lines = sorted(ix.lines_by_order.get(order_id, ()), key=lambda x: x.key)
    rec = [l for l in lines if ix.settled(l)]
    a = OrderActuals(order_id, caps, [p for p in caps if p.get("status") in CAPTURE_OK], lines, rec,
                     [l for l in lines if not ix.settled(l)])
    for l in rec:
        pay = ix.pay_by_txn.get((l.get("provider_code"), l.get("provider_txn_id")))
        pid = pay.key if pay else None
        comps = a.components_by_payment.setdefault(pid, defaultdict(int))
        comps[l.get("line_type")] += l.get("amount_vnd")
    a.components_by_payment = {k: dict(v) for k, v in a.components_by_payment.items()}
    a.refunds_completed = [rf for rf in ix.refunds_by_order.get(order_id, ()) if rf.get("status") == "completed"]
    a.provider_debits = list(ix.debits_by_order.get(order_id, ()))
    a.transfer_credits = list(ix.transfers_by_order.get(order_id, ()))
    a.shipments = list(ix.shipments_by_order.get(order_id, ()))
    a.ar = ix.ar_by_order.get(order_id)
    if money_evidence_usable:
        a.attributed_receipt_vnd = (sum(l.get("amount_vnd") for l in rec)
                                    + sum(b.get("amount_vnd") for b in a.transfer_credits)
                                    + sum(b.get("amount_vnd") for b in a.provider_debits))
        for sid in {l.get("settlement_id") for l in rec} & ix.unbalanced_settlements:
            if ix.sole_order(sid) != order_id:
                # No basis to assign the missing cash to one member of this batch.
                a.attributed_receipt_vnd = None
                break
            detail, _, bank = ix.settlement_amounts(sid)
            a.attributed_receipt_vnd += bank - detail
    return a
