"""Rows a source should hold because another source names them.

A conclusion from absence ("no money came", "not due yet") needs a complete source. A source that lacks rows seldom says so, but its
neighbours do: a payout line quotes the transaction it pays, a paid batch quotes the bank reference. The idea of certifying a table before
its absence counts follows FinRCA-AI-Bench (MIT); no code was copied. Nothing here says who is wrong, only that two sources disagree.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class MissingRow:
    source: str                    # the collection that lacks the row
    value: str                     # the reference its neighbour quotes
    provider: str | None
    amount_vnd: int | None         # what the neighbour says it was worth
    witnesses: tuple[str, ...]     # the records that quote it

    def as_dict(self) -> dict:
        return dict(source=self.source, value=self.value, provider=self.provider, amount_vnd=self.amount_vnd, witnesses=list(self.witnesses))


def missing_payments(ix) -> dict[str, list[MissingRow]]:
    """Per order: transactions a partner paid out that the payment source does not hold."""
    quoted = defaultdict(list)
    for sid, lines in ix.lines_by_settlement.items():
        for line in lines:
            txn, order = line.get("provider_txn_id"), ix.line_order.get(line.key)
            if txn and order and (line.get("provider_code"), txn) not in ix.pay_by_txn:
                quoted[order, line.get("provider_code"), txn].append(line)
    found = defaultdict(list)
    for (order, provider, txn), lines in sorted(quoted.items(), key=lambda item: str(item[0])):
        sale = [line.get("amount_vnd") or 0 for line in lines if line.get("line_type") == "sale"]
        # A capture on file without a transaction id may be this very one, so nothing is known to be missing.
        unnamed = any(p.get("provider_code") == provider and not p.get("provider_txn_id") for p in ix.pays_by_order.get(order, ()))
        if sale and not unnamed:
            found[order].append(MissingRow("payments", txn, provider, sum(sale), tuple(sorted(f"settlement_lines:{line.key}" for line in lines))))
    return found


def missing_credits(ix, payments, as_of: datetime) -> list[MissingRow]:
    """Batches a partner marks as paid by now for these payments, while no bank line carries their reference."""
    found = {}
    for payment in payments:
        for line in ix.lines_by_payment.get(payment.key, ()):
            batch = ix.settlements.get(line.get("settlement_id"))
            if (batch and batch.key not in ix.bank_by_settlement and batch.key not in ix.ambiguous_settlements and batch.get("status") == "paid"
                    and batch.get("bank_reference") and batch.get("net_vnd") and batch.get("paid_out_at") and batch.get("paid_out_at") <= as_of):
                found[batch.key] = MissingRow("bank_statement", batch.get("bank_reference"), batch.get("provider_code"), batch.get("net_vnd"),
                                              (f"settlements:{batch.key}",))
    return [found[key] for key in sorted(found)]
