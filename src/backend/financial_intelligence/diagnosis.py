"""S04 Reconciliation & diagnosis (C02 §4 S04, L3 l3-core-design.md §6).

Each predicate is evidence-based and named by a ``rule_id``. Money deltas are
compared per settlement *component*; every explained delta becomes one
ImpactItem with a stable key, and what is left is an engine residual — never
forced into a catalogue code. Conclusions based on the *absence* of a record
are only drawn when the capability from the Input Requirement Matrix holds.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date

from backend.common.canonical import digest
from backend.data_integration.models import Record
from backend.policy_catalog import PolicySnapshot

from .actuals import OrderActuals, order_actuals
from .context import EngineConfig, EvaluationContext
from .customer_balance import RefundBalance, customer_balance
from .forecast import charge_forecasts, expected_components, first_overdue_date, forecast_order, primary_capture
from .matching import MatchIndex, transfer_block, transfer_credits
from .model import Dim, ExpectedFacts, Finding, ImpactItem, Obligation, OrderState
from .named_transfers import small_surplus
from .witness import MissingRow, missing_credits, missing_payments

FEE_COMPONENTS = ("payment_fee", "commission", "withholding", "shipping_fee")


@dataclass
class Uncertainty:
    kind: str                 # coverage_gap | rail_unverified | unexplained_residual
    target: str
    discriminator: str
    gaps: tuple[str, ...] = ()
    candidates: tuple[str, ...] = ()


@dataclass
class Diagnosis:
    orders: list[OrderState] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    impacts: list[ImpactItem] = field(default_factory=list)
    obligations: list[Obligation] = field(default_factory=list)
    uncertainties: list[Uncertainty] = field(default_factory=list)
    expected: dict[str, ExpectedFacts] = field(default_factory=dict)
    actuals: dict[str, OrderActuals] = field(default_factory=dict)


class _Book:
    """Collects findings/impacts/obligations with stable keys."""

    def __init__(self, ctx: EvaluationContext, policy: PolicySnapshot):
        self.ctx, self.policy, self.mid = ctx, policy, ctx.merchant_id
        self.d = Diagnosis()
        self.by_scope: dict[str, list[Finding]] = defaultdict(list)

    def add(self, scope_type: str, scope_id: str, code: str, rule_id: str, summary: str, evidence,
            impacts: list[tuple[Dim, int, str, str]] = (), exposure: int | None = 0, assumptions=(),
            obligation: tuple[str, str, int | None, bool, bool] | None = None, details: dict | None = None,
            suffix: str = "", certainty: str = "record_backed", refund: RefundBalance | None = None,
            exception: bool = False) -> Finding:
        rc = self.policy.root_causes.get(code)
        fkey = f"{self.mid}:{scope_type}:{scope_id}:{code}" + (f":{suffix}" if suffix else "")
        order_id = scope_id if scope_type == "order" else None
        items = []
        for dim, amount, component, basis in impacts:
            ik = f"{fkey}:{dim.value}:{component}"
            items.append(ImpactItem(ik, order_id, self.mid, dim, amount, basis, component, tuple(sorted(evidence)),
                                    certainty))
        f = Finding(fkey, "", self.mid, scope_type, scope_id, code, rc is not None,
                    bool(rc.is_exception) if rc else exception, rc.loss_stage if rc else "engine",
                    rc.default_owner if rc else None, rule_id, summary, tuple(sorted(set(evidence))),
                    tuple(i.impact_key for i in items), exposure, "record_backed" if certainty == "record_backed"
                    else certainty, tuple(assumptions), (), dict(details or {}))
        f.version = digest({"code": code, "exposure": exposure, "impacts": [(i.dimension, i.amount_vnd) for i in items],
                            "evidence": f.evidence, "assumptions": f.assumptions, "details": f.details})[:16]
        if obligation:
            kind, counterparty, amount, customer_money, books = obligation
            oid = "OBL-" + digest([fkey, kind])[:16]
            self.d.obligations.append(Obligation(oid, self.mid, kind, counterparty, amount, f"{code}:{rule_id}",
                                                 (fkey,), f.impact_keys, customer_money, books,
                                                 details.get("due_basis") if details else None,
                                                 original_vnd=refund.original_vnd if refund else None,
                                                 settled_vnd=refund.settled_vnd if refund else None,
                                                 pending_vnd=refund.pending_vnd if refund else None,
                                                 max_new_request_vnd=refund.max_new_request_vnd if refund else None,
                                                 version=f.version))
            f.obligation_ids = (oid,)
        self.d.findings.append(f)
        self.d.impacts.extend(items)
        self.by_scope[f"{scope_type}:{scope_id}"].append(f)
        return f


def _mapping_corrections(bk: _Book, ix: MatchIndex) -> set[str]:
    """Two signed allocation entries, one economic correction for the source payment."""
    misallocated = set()
    for pid, (oms, gw) in sorted(ix.pay_conflict.items()):
        if pid in ix.payment_alias:
            continue
        amount = ix.payments[pid].get("amount_vnd")
        misallocated.add(oms)
        findings = []
        for oid, sign in ((oms, -1), (gw, 1)):
            f = bk.add("order", oid, "ORDER_MAPPING_ERROR", "DX-MAP-01",
                       "OMS order id and gateway order reference point to different orders; gateway reference wins",
                       [f"payments:{pid}", f"sales_orders:{oms}", f"sales_orders:{gw}"],
                       [(Dim.ALLOCATION, sign * amount, "payment_allocation", "gateway_ref_precedence")]
                       if amount is not None else [], suffix=pid,
                       details=dict(payment_id=pid, from_order_id=oms, to_order_id=gw))
            findings.append(f)
        key = "OBL-" + digest([ix.merchant_id, "correct_mapping", pid])[:16]
        for finding in findings:
            finding.obligation_ids = (key,)
        bk.d.obligations.append(Obligation(
            key, ix.merchant_id, "correct_books", "merchant_finance", amount, "ORDER_MAPPING_ERROR:DX-MAP-01",
            tuple(f.finding_key for f in findings), tuple(k for f in findings for k in f.impact_keys),
            False, True, version=digest([f.version for f in findings])[:16]))
    return misallocated


def _customer_refund(bk: _Book, ix: MatchIndex, order: Record, a: OrderActuals, balance: RefundBalance,
                     cancelled: bool, st: dict) -> None:
    """Keep a gross customer obligation separate from the associated net merchant excess."""
    if cancelled:
        code, rule, component = "CANCEL_NOT_REFUNDED", "DX-CANC-02", "cancelled"
        summary = "cancelled order with a remaining customer balance"
    else:
        code, rule, component = "DUPLICATE_CAPTURE", "DX-DUP-02", "duplicate"
        summary = "successful captures exceed the payable amount after completed refunds"
    refs = [f"sales_orders:{order.key}"] + [f"payments:{p.key}" for p in a.ok_captures]
    refs.extend(f"refunds:{rf.key}" for rf in ix.refunds_by_order.get(order.key, ()))
    refs.extend(f"settlement_lines:{line.key}" for line in a.lines)
    gross = balance.remaining_vnd
    net = 0
    for part in balance.allocations:
        received = a.received_for_payment(part["payment_id"])
        if received is None:
            # Gross remains payable regardless of whether the processor has paid the merchant.
            st["unknown"] = True
            bk.d.uncertainties.append(Uncertainty("coverage_gap", f"sales_orders:{order.key}",
                                                  "no receipt bound to excess capture"))
            continue
        applied = part["captured_vnd"] - part["original_vnd"]
        net += max(0, min(part["remaining_vnd"], received - applied))
    impacts = [(Dim.CUSTOMER_REFUND, gross, component + "_gross", "original gross less completed refunds")]
    if not st["unknown"]:
        impacts.append((Dim.EXCESS, net, component + "_net", "net receipt for outstanding excess"))
    bk.add("order", order.key, code, rule, summary, refs, impacts, None if st["unknown"] else -net,
           obligation=("refund_customer", "customer", gross, True, True), details=balance.details(), refund=balance)
    st.update(refund_gross=gross, money="excess")


def _customer_debt(ix: MatchIndex, cfg: EngineConfig, order: Record, a: OrderActuals, has: dict) -> int:
    """What the customer still owes on delivered goods, from the money captured and not from the partner's label.

    A payment still pending, or a payments export that may lack rows, can explain the gap: nobody is chased then.
    """
    payable = order.get("customer_payable_vnd")
    if (type(payable) is not int or not has["capture_absence"] or (order.get("fulfillment_status") or "") not in cfg.fulfilled_statuses
            or any(p.get("status") in ("pending", "held") for p in ix.captures(order.key))
            or any(p.key in ix.pay_conflict or type(p.get("amount_vnd")) is not int for p in a.ok_captures)):
        return 0
    return max(0, payable - sum(p.get("amount_vnd") for p in a.ok_captures))


def _paid_status(ctx: EvaluationContext, order: Record) -> bool:
    return (order.get("oms_payment_status") or "") in ctx.engine_config.oms_collected_statuses


def _settlement_gaps(bk: _Book, ix: MatchIndex, has: dict) -> set[str]:
    """Retain the two signed differences independently, without pro-rating a batch to orders."""
    affected = set()
    for sid in sorted(ix.unbalanced_settlements):
        lines, header, bank = ix.settlement_amounts(sid)
        order_ids = sorted({ix.line_order[row.key] for row in ix.lines_by_settlement[sid]} - {None})
        movements = ix.bank_by_settlement.get(sid, ())
        refs = [f"settlements:{sid}"] + [f"settlement_lines:{row.key}" for row in ix.lines_by_settlement[sid]]
        refs.extend(f"bank_statement:{row.key}" for row in movements)
        details = dict(order_ids=order_ids, lines_vnd=lines, header_vnd=header, bank_vnd=bank)
        partner = ix.settlements[sid].get("provider_code")
        gaps = []
        if lines is not None and lines != header and has["settlement_components"]:
            gaps.append(("ENG_BATCH_HEADER_GAP", "detail_minus_header", lines - header))
        # The credits on file already differ from the batch. An export that may lack rows is a reason to check, not to stay silent.
        if bank is not None and header != bank:
            gaps.append(("ENG_BATCH_BANK_GAP", "header_minus_bank", header - bank))
        for code, stage, gap in gaps:
            dim = Dim.SHORTFALL if gap > 0 else Dim.EXCESS
            target = ("settlement", sid)
            suffix = ""
            if (stage == "header_minus_bank" and bank == 0 and header == lines and header > 0
                    and any(ix.bank_class[row.key].rule_id == "BK-REVERSAL" for row in movements)
                    and (oid := ix.sole_order(sid))):
                # Both the credit and its reversal bind to a single order. Never
                # report this again as a late payment or as a second batch loss.
                target, suffix, code = ("order", oid), sid, "ENG_PAYOUT_REVERSAL"
            affected.update(order_ids)
            bk.add(*target, code, "DX-BATCH-01", "settlement requires reconciliation: " + stage, refs,
                   [(dim, abs(gap), stage, stage)], gap, details={**details, "stage": stage, "settlement_id": sid},
                   obligation=("verify_settlement", partner, abs(gap), False, False), suffix=suffix,
                   certainty="provisional", exception=True)
            bk.d.uncertainties.append(Uncertainty("unexplained_residual", f"settlements:{sid}", stage,
                                                  candidates=tuple(refs)))
    return affected


def _books_cash(ar: Record | None) -> int:
    if ar is None:
        return 0
    return (ar.get("bank_booked_vnd") or 0) + (ar.get("cash_booked_vnd") or 0)


def _set_comparison_net(policy: PolicySnapshot, order: Record, expected: ExpectedFacts) -> None:
    """Value the full order without treating the comparison as a payout forecast."""
    payable = order.get("customer_payable_vnd")
    if not expected.contract_id or payable is None:
        return
    term = next((term for term in policy.contracts if term.contract_id == expected.contract_id), None)
    if term is not None:
        expected.components = expected_components(order, term, payable)
        expected.investigation_net_vnd = sum(expected.components.values())
        expected.assumptions += ("full-order comparison at contracted terms; not a scheduled payout",)


def _unclaimed_credits(ix: MatchIndex, pay: Record | None, order: Record, cfg: EngineConfig) -> list[Record]:
    """Customer money nobody claimed, booked from the day before to twice the matching window after the transfer."""
    if (pay is None or transfer_block(ix, pay) is not None or not pay.get("initiated_at")
            or (order.get("fulfillment_status") or "") not in cfg.fulfilled_statuses):
        return []
    start = pay.get("initiated_at").date()
    # The surplus of a transfer that named another order may be the money of this one, so its customer is not chased either.
    return [b for b in transfer_credits(ix) if (b.key not in ix.bank_payment or ix.surplus.get(b.key, 0) >= pay.get("amount_vnd"))
            and -1 <= (b.get("booking_date") - start).days <= 2 * cfg.transfer_window_days]


def diagnose(ctx: EvaluationContext, policy: PolicySnapshot, ix: MatchIndex, caps: dict) -> Diagnosis:
    bk = _Book(ctx, policy)
    cfg = ctx.engine_config
    as_of = ctx.as_of_date
    has = {k: v.available for k, v in caps.items()}
    money_usable = has["settlement_components"] and has["bank_receipt"]
    missing = {k: v.reasons for k, v in caps.items() if not v.available}

    misallocated = _mapping_corrections(bk, ix)
    batch_review = _settlement_gaps(bk, ix, has)
    unseen = missing_payments(ix)

    contested: dict[str, set[str]] = {}
    for item in ix.ambiguities:
        refs = {item.target, *item.candidates}
        if any(ref.startswith("bank_statement:") for ref in refs):
            for ref in refs:
                contested.setdefault(ref, set()).update(refs)

    states: dict[str, dict] = {}
    for oid in sorted(ix.orders):
        o = ix.orders[oid]
        f = forecast_order(ix, policy, o)
        a = order_actuals(ix, oid, money_usable)
        bk.d.expected[oid] = f
        bk.d.actuals[oid] = a
        st = {"money": None, "transit": 0, "refund_gross": 0, "recheck": None, "unknown": False}
        states[oid] = st
        scope = ("order", oid)
        ev_order = [f"sales_orders:{oid}"]
        pay, ok = primary_capture(ix, oid)

        if f.rail_basis == "domestic_fallback":
            bk.d.uncertainties.append(Uncertainty("rail_unverified", f"sales_orders:{oid}",
                                                  "observed fees do not establish a unique rail"))

        def unknown(gap_caps: list[str], why: str) -> None:
            gaps = tuple(g for c in gap_caps for g in missing.get(c, ()))
            bk.add(*scope, "ENG_COVERAGE_UNKNOWN", "CV-01", why, ev_order, exposure=None,
                   details={"capabilities": gap_caps, "gaps": list(gaps)})
            bk.d.uncertainties.append(Uncertainty("coverage_gap", f"sales_orders:{oid}", why, gaps))
            st["unknown"] = True

        def behind(rows: list[MissingRow]) -> None:
            """Another source quotes rows this one does not hold, so nothing may rest on their absence."""
            why = "another source quotes records that are missing here"
            refs = tuple(ref for row in rows for ref in row.witnesses)
            bk.add(*scope, "ENG_COVERAGE_UNKNOWN", "CV-02", why, [*ev_order, *refs], exposure=None,
                   details={"missing_rows": [row.as_dict() for row in rows]})
            bk.d.uncertainties.append(Uncertainty("missing_rows", f"sales_orders:{oid}", why, candidates=refs))
            st["unknown"] = True

        if unseen.get(oid):
            behind(unseen[oid])
            continue

        if oid in misallocated and not a.ok_captures:
            st["money"] = "misallocated"
            continue

        # ---------------------------------------------------------------- no successful capture
        if not a.ok_captures:
            status = pay.get("status") if pay else None
            if status == "held":
                _held(bk, ctx, ix, o, f, a, pay, has, unknown, st)
                continue
            if status == "partial":
                debt = (o.get("customer_payable_vnd") or 0) - (pay.get("amount_vnd") or 0)
                if (o.get("fulfillment_status") or "") in cfg.fulfilled_statuses and debt > 0:
                    bk.add(*scope, "PARTIAL_PAYMENT", "DX-PART-01", "goods delivered, customer paid only part",
                           ev_order + [f"payments:{pay.key}"],
                           [(Dim.SHORTFALL, debt, "customer_payable", "payable - paid"),
                            (Dim.CUSTOMER_DEBT, debt, "customer_payable", "payable - paid")], debt,
                           obligation=("collect_from_customer", "customer", debt, False, False))
                    st["money"] = "short"
                    _reconcile_received(bk, ctx, policy, ix, o, f, a, set(), st, partial_paid=pay.get("amount_vnd"))
                    continue
            if a.transfer_credits:
                _set_comparison_net(policy, o, f)
                amt = sum(b.get("amount_vnd") for b in a.transfer_credits)
                extra = sum(ix.surplus.get(b.key, 0) for b in a.transfer_credits)
                if extra and not small_surplus(cfg, amt, extra):
                    bk.d.uncertainties.append(Uncertainty("transfer_surplus", f"sales_orders:{oid}",
                                                          "the customer sent more than this order costs"))
                bk.add(*scope, "TRANSFER_UNMATCHED", "DX-TRF-04" if extra else "DX-TRF-01",
                       "the order named in the bank text is paid in full, the surplus is kept apart" if extra else
                       "bank credit matched one-to-one to the transfer, but the payment is still marked pending",
                       ev_order + [f"bank_statement:{b.key}" for b in a.transfer_credits]
                       + ([f"payments:{pay.key}"] if pay else []),
                       [(Dim.UNAPPLIED, amt, "bank_credit", "matched credit")], 0,
                       obligation=("allocate_receipt", "merchant_finance", amt, False, True),
                       details=dict(surplus_vnd=extra, surplus_small=small_surplus(cfg, amt, extra)) if extra else None)
                st["money"] = "unapplied"
                continue
            if _paid_status(ctx, o) and _books_cash(a.ar) > 0:
                # "no money for this order" needs complete captures AND attributable payouts (lines + bank)
                if not (has["capture_absence"] and has["bank_absence"] and has["payout_absence"]):
                    unknown(["capture_absence", "bank_absence", "payout_absence"],
                            "cannot confirm absence of capture/bank credit")
                    continue
                _set_comparison_net(policy, o, f)
                amt = o.get("customer_payable_vnd") or 0
                bk.add(*scope, "FALSE_PAYMENT_SUCCESS", "DX-FPS-01",
                       "OMS and books record money but no successful capture and no bank credit exist",
                       ev_order + ([f"payments:{pay.key}"] if pay else []) + [f"ar_subledger:{a.ar.key}"],
                       [(Dim.SHORTFALL, amt, "customer_payable", "customer_payable")], amt,
                       obligation=("investigate_shortfall", pay.get("provider_code") if pay else "pos", amt, False, True))
                st["money"] = "short"
                continue
            rivals = contested.get(f"payments:{pay.key}") if pay else None
            if rivals:
                # AC-M3.1: real money is waiting, but nothing says which order it pays. Do not chase either customer.
                bk.add(*scope, "ENG_AMBIGUOUS_MATCH", "DX-TRF-02", "one bank credit fits several pending transfers",
                       ev_order + sorted(rivals | {f"payments:{pay.key}"}), exposure=None,
                       details={"payable_vnd": pay.get("amount_vnd"), "predicate_assumed": True})
                bk.d.uncertainties.append(Uncertainty("ambiguous_transfer", f"sales_orders:{oid}",
                                                      "a bank credit may belong to this order"))
                st["unknown"] = True
                continue
            nearby = _unclaimed_credits(ix, pay, o, cfg)
            if nearby:
                # Merged, split or short transfers never fit one order to the dong. The goods are gone and money is waiting.
                bk.add(*scope, "ENG_AMBIGUOUS_MATCH", "DX-TRF-03",
                       "goods delivered, transfer pending, and unallocated customer credits arrived around that time",
                       ev_order + [f"payments:{pay.key}"] + [f"bank_statement:{b.key}" for b in nearby], exposure=None,
                       details={"payable_vnd": pay.get("amount_vnd"), "predicate_assumed": True})
                bk.d.uncertainties.append(Uncertainty("ambiguous_transfer", f"sales_orders:{oid}",
                                                      "an unallocated bank credit may belong to this order"))
                st["unknown"] = True
                continue
            bk.add(*scope, "ENG_UNPAID_NO_CAPTURE", "DX-NOCAP-01", "no successful capture and nothing booked as paid",
                   ev_order + ([f"payments:{pay.key}"] if pay else []), exposure=0)
            st["money"] = "no_capture"
            continue

        # ---------------------------------------------------------------- successful capture(s)
        balance = customer_balance(ctx, ix, oid)
        if balance.conflict or (balance.original_vnd and not (has["refund_absence"] and has["capture_absence"])):
            ev_order.extend(sorted(ix.money_conflicts.get(oid, ())))
            ev_order.extend(f"payments:{p.key}" for p in a.ok_captures)
            ev_order.extend(f"refunds:{row.key}" for row in ix.refunds_by_order.get(oid, ()))
            ev_order.extend(f"settlement_lines:{line.key}" for line in a.lines if line.get("line_type") == "refund")
            st["refund_balance"] = dict(original_vnd=None, settled_vnd=None, pending_vnd=None, remaining_vnd=None,
                                        max_new_request_vnd=0, status="unverified")
            unknown([] if balance.conflict else ["refund_absence", "capture_absence"],
                    balance.conflict or "cannot confirm outstanding customer refund")
            continue
        if balance.original_vnd:
            st["refund_balance"] = balance.details()
        cancelled = o.get("fulfillment_status") in cfg.cancelled_statuses
        excluded = {part["payment_id"] for part in balance.allocations
                    if not cancelled and part["original_vnd"] == part["captured_vnd"]}
        if balance.remaining_vnd:
            _customer_refund(bk, ix, o, a, balance, cancelled, st)
        if not cancelled:
            st["excess_sale"] = sum(part["original_vnd"] for part in balance.allocations
                                    if part["payment_id"] not in excluded)

        debt = 0 if cancelled else _customer_debt(ix, cfg, o, a, has)
        if debt:
            bk.add(*scope, "PARTIAL_PAYMENT", "DX-PART-02", "goods delivered, successful captures total less than the payable amount",
                   ev_order + [f"payments:{p.key}" for p in a.ok_captures],
                   [(Dim.SHORTFALL, debt, "customer_payable", "payable - captured"),
                    (Dim.CUSTOMER_DEBT, debt, "customer_payable", "payable - captured")], debt,
                   obligation=("collect_from_customer", "customer", debt, False, False))
            st["money"] = "short"
        elif (not cancelled and not has["capture_absence"] and type(o.get("customer_payable_vnd")) is int
              and (o.get("fulfillment_status") or "") in cfg.fulfilled_statuses
              and sum(p.get("amount_vnd") or 0 for p in a.ok_captures) < o.get("customer_payable_vnd")):
            unknown(["capture_absence"], "captures on file total less than the payable amount, but the payments export may lack rows")
        paid_part = o.get("customer_payable_vnd") - debt if debt else None

        for b in a.provider_debits:
            amt = -(b.get("amount_vnd") or 0)
            bk.add(*scope, "CHARGEBACK", "DX-CB-01", "provider debited the account for this order",
                   ev_order + [f"bank_statement:{b.key}"], [(Dim.SHORTFALL, amt, "provider_debit", "|debit|")], amt,
                   ("Dispute fee cannot be separated from the debit; one impact kept",),
                   ("dispute_debit", pay.get("provider_code"), amt, False, True), suffix=b.key)
            st["money"] = st["money"] or "realized_loss"

        method = pay.get("method_code")
        if method in cfg.self_custody_methods:
            # money stays with the merchant (cash drawer); no payout is ever expected
            if st["money"] is None:
                st["money"] = "received"
            _books(bk, ctx, policy, ix, o, f, a, excluded, st)
            continue

        captured = sum(p.get("amount_vnd") or 0 for p in a.ok_captures)
        if (method not in cfg.carrier_methods and (len(a.ok_captures) > 1 or captured != o.get("customer_payable_vnd"))
                and None not in a.components_by_payment and (legs := charge_forecasts(ix, policy, o, a.ok_captures))):
            _by_charge(bk, ctx, policy, ix, o, f, a, legs, excluded, st, unknown, behind, has, oid in batch_review)
            continue

        if a.received_lines:
            if oid in batch_review:
                st["money"] = st["money"] or "batch_review"
            _reconcile_received(bk, ctx, policy, ix, o, f, a, excluded, st, partial_paid=paid_part)
            continue

        # ---------------------------------------------------------------- nothing received yet
        if any(line.get("settlement_id") in ix.ambiguous_settlements | ix.unbalanced_settlements
               for line in a.pending_lines):
            unknown([], "settlement references or totals require verification before attributing cash")
            continue
        due = f.due_with_grace
        net = f.investigation_net_vnd - debt if debt and f.investigation_net_vnd is not None else f.investigation_net_vnd
        is_cod = method in cfg.carrier_methods
        need = "cod_remittance" if is_cod else "payout_absence"
        if due is None:
            unknown([need], "no grace policy for the rail; overdue status cannot be decided")
            continue
        if as_of > due:
            if not has[need] or (is_cod and not has["payout_absence"]):
                unknown([need, "payout_absence"], "payout absence cannot be confirmed with current coverage")
                continue
            if is_cod:
                carrier = (a.shipments[0].get("carrier") if a.shipments else None) or pay.get("provider_code")
                bk.add(*scope, "COD_NOT_REMITTED", "DX-COD-01",
                       "carrier collected COD, no remittance line or payout after due date + grace",
                       ev_order + [f"payments:{pay.key}"] + [f"cod_shipments:{s.key}" for s in a.shipments],
                       [(Dim.SHORTFALL, net, "cod_net", "COD net of carrier fee")], net, f.assumptions,
                       ("collect_from_partner", carrier, net, False, False), details={"due_with_grace": due})
            else:
                bk.add(*scope, "SETTLEMENT_LATE", "DX-LATE-01",
                       "successful capture, no payout line after due date + grace, not on hold",
                       ev_order + [f"payments:{pay.key}"], [(Dim.SHORTFALL, net, "expected_net", f.rail_basis or "")],
                       net, f.assumptions, ("collect_from_partner", pay.get("provider_code"), net, False, False),
                       details={"due_with_grace": due},
                       certainty="assumed" if f.rail_basis == "domestic_fallback" else "record_backed")
            st["money"] = st["money"] or "short"
        else:
            if not has[need]:
                unknown([need], "cannot tell in-transit from received with current coverage")
                continue
            if lost := missing_credits(ix, a.ok_captures, ctx.as_of):
                behind(lost)
                continue
            recheck = first_overdue_date(due)
            bk.add(*scope, "IN_TRANSIT", "DX-TRANSIT-01", "payout not due yet (within SLA + grace)",
                   ev_order + [f"payments:{pay.key}"], [(Dim.TRANSIT, net, "expected_net", "expected net")], 0,
                   f.assumptions, ("watch", pay.get("provider_code"), net, False, False),
                   details={"due_with_grace": due, "recheck_on": recheck, "due_basis": "due_with_grace"})
            st["transit"] = net or 0
            st["recheck"] = recheck
            st["money"] = st["money"] or "in_transit"

    _general_ledger(bk, ix)
    _cash_drawer(bk, ctx, ix, has, missing)
    _finalize_states(bk, ix, states, has)
    return bk.d


# ---------------------------------------------------------------------------- one order, several charges
def _by_charge(bk: _Book, ctx, policy, ix, o: Record, f: ExpectedFacts, a: OrderActuals, legs: dict, excluded: set[str], st, unknown, behind,
               has, in_batch_review: bool) -> None:
    """Follow every charge until its own money arrives. One payout received says nothing about the others."""
    arrived = [p for p in a.ok_captures if p.key in a.components_by_payment]
    unclear = ix.ambiguous_settlements | ix.unbalanced_settlements
    open_ = [p for p in a.ok_captures if p not in arrived
             and not any(line.get("settlement_id") in unclear for line in ix.lines_by_payment.get(p.key, ()))]
    if arrived:
        if in_batch_review:
            st["money"] = st["money"] or "batch_review"
        kept = [p for p in arrived if p.key not in excluded]
        if f.components is not None and kept:
            facts = replace(f, components={**f.components, "payment_fee": sum(legs[p.key].components["payment_fee"] for p in kept)})
            st["excess_sale"] = 0            # expected sale below is what these charges took, any excess included
            _reconcile_received(bk, ctx, policy, ix, o, facts, a, excluded, st, books=not open_,
                                partial_paid=sum(p.get("amount_vnd") for p in kept) + f.components["platform_subsidy"])
    late, waiting = [], []
    for p in open_:
        due = legs[p.key].due_with_grace
        if due is None or not has["payout_absence"]:
            unknown(["payout_absence"], "payout of one charge cannot be confirmed with current coverage")
            return
        (late if ctx.as_of_date > due else waiting).append(p)
    if lost := missing_credits(ix, waiting, ctx.as_of):
        behind(lost)
        return
    # Invoice-level deductions are recognized once, on the first charge of the order.
    whole = lambda p: sum(legs[p.key].components[k] for k in ("commission", "withholding", "shipping_fee", "platform_subsidy")) if p is a.ok_captures[0] else 0
    net = lambda rows: sum(p.get("amount_vnd") + legs[p.key].components["payment_fee"] + whole(p) for p in rows)
    assumed = tuple(dict.fromkeys(x for p in open_ for x in legs[p.key].assumptions))
    base = [f"sales_orders:{o.key}"]
    if late:
        amount, due = net(late), max(legs[p.key].due_with_grace for p in late)
        bk.add("order", o.key, "SETTLEMENT_LATE", "DX-LATE-01", "successful capture, no payout line after due date + grace, not on hold",
               base + [f"payments:{p.key}" for p in late], [(Dim.SHORTFALL, amount, "expected_net", "charges not paid out")], amount, assumed,
               ("collect_from_partner", late[0].get("provider_code"), amount, False, False),
               details={"due_with_grace": due, "payment_ids": [p.key for p in late]}, certainty="assumed" if assumed else "record_backed")
        st["money"] = st["money"] if st["money"] in ("excess", "short") else "short"
    if waiting:
        amount, due = net(waiting), max(legs[p.key].due_with_grace for p in waiting)
        recheck = first_overdue_date(min(legs[p.key].due_with_grace for p in waiting))
        bk.add("order", o.key, "IN_TRANSIT", "DX-TRANSIT-01", "payout not due yet (within SLA + grace)",
               base + [f"payments:{p.key}" for p in waiting], [(Dim.TRANSIT, amount, "expected_net", "charges not due yet")], 0, assumed,
               ("watch", waiting[0].get("provider_code"), amount, False, False),
               details={"due_with_grace": due, "recheck_on": recheck, "due_basis": "due_with_grace", "payment_ids": [p.key for p in waiting]})
        st["transit"], st["recheck"] = amount, recheck
        st["money"] = st["money"] if st["money"] not in (None, "received") else "in_transit"


# ---------------------------------------------------------------------------- held
def _held(bk: _Book, ctx, ix: MatchIndex, o: Record, f: ExpectedFacts, a: OrderActuals, pay, has, unknown,
          st) -> None:
    oid, as_of = o.key, ctx.as_of_date
    due, net = f.due_with_grace, f.investigation_net_vnd
    ev = [f"sales_orders:{oid}", f"payments:{pay.key}"]
    if a.received_lines:            # the hold was released and paid out: reconcile like any payout
        _reconcile_received(bk, ctx, bk.policy, ix, o, f, a, set(), st)
        return
    if due is None:
        unknown(["payout_absence"], "no internal schedule for the held capture")
        return
    if as_of > due:
        if not has["payout_absence"]:
            unknown(["payout_absence"], "payout absence cannot be confirmed")
            return
        bk.add("order", oid, "PROVIDER_HOLD", "DX-HOLD-01", "capture on hold past the internal schedule + grace",
               ev, [(Dim.SHORTFALL, net, "held_net", "internal schedule net")], net,
               f.assumptions, ("collect_from_partner", pay.get("provider_code"), net, False, False),
               details={"due_with_grace": due, "hold_reason": pay.get("failure_reason")})
        st["money"] = "short"
    else:
        if not has["payout_absence"]:
            unknown(["payout_absence"], "cannot tell in-transit from received with current coverage")
            return
        recheck = first_overdue_date(due)
        bk.add("order", oid, "IN_TRANSIT", "DX-TRANSIT-02", "held capture still inside internal schedule + grace",
               ev, [(Dim.TRANSIT, net or 0, "held_net", "internal schedule net")], 0, f.assumptions,
               ("watch", pay.get("provider_code"), net, False, False),
               details={"due_with_grace": due, "recheck_on": recheck})
        st["transit"], st["recheck"], st["money"] = net or 0, recheck, "in_transit"


# ---------------------------------------------------------------------------- received payout: components
def _completed_refunds(ctx: EvaluationContext, actual: OrderActuals) -> int | None:
    """A settlement debit alone cannot establish a completed customer refund."""
    total = 0
    for row in actual.refunds_completed:
        amount, completed = row.get("amount_vnd"), row.get("completed_at")
        if (type(amount) is not int or amount <= 0 or not completed or completed > ctx.as_of
                or (row.get("requested_at") and completed < row.get("requested_at"))):
            return None
        total += amount
    return total


def _reconcile_received(bk: _Book, ctx, policy, ix, o: Record, f: ExpectedFacts, a: OrderActuals,
                        excluded: set[str], st, partial_paid: int | None = None, books: bool = True) -> None:
    oid = a.order_id
    if not a.received_lines:
        return
    if f.components is None:
        bk.d.uncertainties.append(Uncertainty("unexplained_residual", f"sales_orders:{oid}",
                                              "payout received but no contractual expectation"))
        return
    exp = dict(f.components)
    if partial_paid is not None:
        exp["sale"] = partial_paid
    act = a.components(excluded)
    ev = [f"sales_orders:{oid}"] + [f"settlement_lines:{l.key}" for l in a.received_lines]
    pay = a.ok_captures[0] if a.ok_captures else (a.captures[0] if a.captures else None)
    prov = pay.get("provider_code") if pay else None
    residual: dict[str, int] = {}

    # sale: shipping omitted is an exact, evidence-backed shape of the delta
    d_sale = act.get("sale", 0) - exp["sale"] - st.get("excess_sale", 0)
    ship = o.get("shipping_customer_vnd") or 0
    if d_sale == -ship and ship > 0 and exp["sale"] != 0:
        bk.add("order", oid, "SHIPPING_OMITTED", "DX-SHIP-01", "sale line lacks exactly the customer shipping fee",
               ev, [(Dim.SHORTFALL, ship, "sale", "shipping_customer")], ship,
               obligation=("collect_from_partner", prov, ship, False, False))
        st["money"] = st["money"] or "short"
    elif d_sale:
        residual["sale"] = d_sale

    for comp in ("platform_subsidy",):
        d = act.get(comp, 0) - exp[comp]
        if d < 0:
            bk.add("order", oid, "ENG_UNEXPLAINED_RESIDUAL", "DX-SUB-01",
                   "expected platform subsidy missing from the settlement; verify eligibility", ev,
                   [(Dim.SHORTFALL, -d, comp, "expected subsidy - settled subsidy")], -d,
                   obligation=("verify_settlement", prov, -d, False, False),
                   details={"residual_by_component": {comp: d}, "total": d}, suffix=comp,
                   certainty="provisional", exception=True)
            bk.d.uncertainties.append(Uncertainty("unexplained_residual", f"sales_orders:{oid}",
                                                  "verify eligibility and settlement of the platform subsidy"))
            st["money"] = st["money"] or "short"
        elif d:
            residual[comp] = d

    for comp in FEE_COMPONENTS:
        d = act.get(comp, 0) - exp[comp]
        if d < 0:
            bk.add("order", oid, "FEE_OVERCHARGE", "DX-FEE-01", f"{comp} deducted above the effective contract",
                   ev + ([f"contracts:{f.contract_id}"] if f.contract_id else []),
                   [(Dim.SHORTFALL, -d, comp, f"actual - contract ({f.rail_basis})")], -d, f.assumptions,
                   ("collect_from_partner", prov, -d, False, False), suffix=comp,
                   certainty="assumed" if f.rail_basis == "domestic_fallback" else "record_backed")
            st["money"] = st["money"] or "short"
        elif d > 0:
            residual[comp] = d

    pen = act.get("penalty", 0)
    if pen:
        delivered, promise = o.get("delivered_at"), o.get("promise_deliver_by")
        if delivered and promise and delivered <= promise:
            bk.add("order", oid, "PAYOUT_NETTING", "DX-NET-01", "penalty deducted although delivery was on time",
                   ev, [(Dim.SHORTFALL, -pen, "penalty", "|penalty|")], -pen,
                   obligation=("collect_from_partner", prov, -pen, False, False))
            st["money"] = st["money"] or "short"
        elif not (delivered and promise):
            residual["penalty"] = pen
        # late delivery: penalty is a valid deduction, explained

    ref = act.get("refund", 0)
    if ref:
        refunded = _completed_refunds(ctx, a)
        if -ref != refunded:
            residual["refund"] = ref + (refunded or 0)

    adj = act.get("adjustment", 0)
    if adj:
        residual["adjustment"] = adj

    if residual:
        total = sum(residual.values())
        bk.add("order", oid, "ENG_UNEXPLAINED_RESIDUAL", "DX-RES-01",
               "component deltas not explained by any evidence-based predicate", ev,
               [(Dim.RESIDUAL, v, k, "actual - expected") for k, v in sorted(residual.items())], 0,
               details={"residual_by_component": residual, "total": total})
        bk.d.uncertainties.append(Uncertainty("unexplained_residual", f"sales_orders:{oid}",
                                              f"residual {total} on {sorted(residual)}"))

    st["money"] = st["money"] or "received"
    if books:                               # with a payout still on its way the ledger is ahead of the settlement
        _books(bk, ctx, policy, ix, o, f, a, excluded, st)


# ---------------------------------------------------------------------------- books
def _books(bk: _Book, ctx, policy: PolicySnapshot, ix, o: Record, f: ExpectedFacts, a: OrderActuals,
           excluded: set[str], st) -> None:
    oid, ar = a.order_id, a.ar
    if ar is None or excluded:
        return          # duplicate capture: books naturally differ, handled by the refund/void case
    act = a.components(excluded)
    ev = [f"sales_orders:{oid}", f"ar_subledger:{ar.key}"] + [f"settlement_lines:{l.key}" for l in a.received_lines]

    def acc(code, rule, summary, gap, comp, suffix=""):
        bk.add("order", oid, code, rule, summary, ev, [(Dim.ACCOUNTING, gap, comp, "settlement - booked")], 0,
               obligation=("correct_books", "merchant_finance", gap, False, True), suffix=suffix, exception=True)

    fee = -act.get("payment_fee", 0)
    booked = ar.get("fee_booked_vnd") or 0
    if fee and booked != fee:
        stale = None
        pay = a.ok_captures[0] if a.ok_captures else None
        if pay and f.contract_id:
            cur = next((c for c in policy.contracts if c.contract_id == f.contract_id), None)
            for v in policy.versions_of_rail(ix.merchant_id, cur.provider_code, cur.method_code, cur.rail_code):
                if v.contract_id != cur.contract_id and -expected_components(o, v, f.paid_amount_vnd or 0)["payment_fee"] == booked:
                    stale = v
        if booked == 0:
            acc("FEE_NOT_ACCRUED", "BK-FEE-01", "settlement fee not booked", fee, "payment_fee")
        elif stale is not None:
            bk.add("order", oid, "STALE_FEE_SCHEDULE", "BK-FEE-02",
                   "books use a fee from another contract version of the same rail", ev + [f"contracts:{stale.contract_id}"],
                   [(Dim.ACCOUNTING, fee - booked, "payment_fee", "settlement - booked")], 0,
                   obligation=("correct_books", "merchant_finance", fee - booked, False, True),
                   details={"booked_contract": stale.contract_id, "effective_contract": f.contract_id})
        else:
            acc("ENG_BOOKS_MISMATCH", "BK-GEN-01", "fee booked differs from settlement", fee - booked, "payment_fee",
                "payment_fee")
    for comp, col, code in (("commission", "commission_booked_vnd", "COMMISSION_NOT_ACCRUED"),
                            ("withholding", "withholding_booked_vnd", "WITHHOLDING_NOT_ACCRUED"),
                            ("shipping_fee", "shipping_expense_booked_vnd", None)):
        actual = -act.get(comp, 0)
        b = ar.get(col) or 0
        if actual and b != actual:
            if b == 0 and code:
                acc(code, "BK-" + comp.upper()[:4], f"{comp} on the payout not booked", actual, comp)
            else:
                acc("ENG_BOOKS_MISMATCH", "BK-GEN-01", f"{comp} booked differs from settlement", actual - b, comp, comp)
    sub = act.get("platform_subsidy", 0)
    if sub > 0 and (ar.get("liability_3387_vnd") or 0) > 0:
        acc("PLATFORM_SUBSIDY_MISSING", "BK-SUB-01", "platform subsidy received but parked in 3387 instead of revenue",
            ar.get("liability_3387_vnd"), "platform_subsidy")
    ref = -act.get("refund", 0)
    if ref > 0 and ref == _completed_refunds(ctx, a) and (ar.get("revenue_511_vnd") or 0) > 0:
        ev.extend(f"refunds:{rf.key}" for rf in a.refunds_completed)
        acc("REFUND_NOT_SYNCED", "BK-REF-01", "refund completed and deducted from payout, revenue not reversed",
            ref, "refund")


# The subledger column each general ledger account must agree with, and the side that increases it.
_GL_ACCOUNTS = {
    "111": ("cash_booked_vnd", 1), "112": ("bank_booked_vnd", 1), "131": ("open_ar_vnd", 1),
    "3331": ("vat_amount_vnd", -1), "3387": ("liability_3387_vnd", -1), "511": ("revenue_511_vnd", -1),
    "641": ("shipping_expense_booked_vnd", 1), "642": ("fee_booked_vnd", 1),
    "6422": ("commission_booked_vnd", 1), "811": ("withholding_booked_vnd", 1),
}


def _general_ledger(bk: _Book, ix: MatchIndex) -> None:
    """R05: a correct receivable subledger does not excuse a wrong general ledger posting on the same order."""
    for oid, lines in sorted(ix.journal_by_order.items()):
        ar = ix.ar_by_order.get(oid)
        posted = max((line.get("posted_at") for line in lines if line.get("posted_at")), default=None)
        if ar is None or not posted or not ar.get("updated_at") or ar.get("updated_at") > posted:
            continue  # A subledger corrected after the last posting is newer than this journal, not in conflict with it.
        totals: dict[str, int] = defaultdict(int)
        for line in lines:
            totals[line.get("account_code")] += (line.get("debit_vnd") or 0) - (line.get("credit_vnd") or 0)
        gaps = {}
        for account in sorted(totals.keys() | _GL_ACCOUNTS.keys()):
            column, side = _GL_ACCOUNTS.get(account, (None, 1))
            if column and ar.get(column) is None:
                continue
            if gap := totals.get(account, 0) - side * (ar.get(column) if column else 0):
                gaps[account] = gap
        if not gaps:
            continue
        # Moving one amount between two accounts shows up twice. Count the correction once.
        amount = max(sum(v for v in gaps.values() if v > 0), -sum(v for v in gaps.values() if v < 0))
        bk.add("order", oid, "ENG_BOOKS_MISMATCH", "BK-GL-01", "general ledger differs from the receivable subledger",
               [f"sales_orders:{oid}", f"ar_subledger:{ar.key}"]
               + [f"gl_journal:{line.key}" for line in lines if line.get("account_code") in gaps],
               [(Dim.ACCOUNTING, amount, "general_ledger", "journal - subledger")], 0,
               obligation=("correct_books", "merchant_finance", amount, False, True),
               details={"account_gaps": gaps}, suffix="general_ledger", exception=True)


# ---------------------------------------------------------------------------- cash drawer
def _cash_drawer(bk: _Book, ctx, ix: MatchIndex, has, missing) -> None:
    if not ix.cash_days:
        return
    cfg = ctx.engine_config
    by_day: dict[date, list[Record]] = defaultdict(list)
    for oid, o in ix.orders.items():
        pay, ok = primary_capture(ix, oid)
        if pay and ok and pay.get("method_code") in cfg.self_custody_methods:
            t = pay.get("completed_at") or pay.get("initiated_at")
            by_day[t.date()].append(o)
    for day, rec in sorted(ix.cash_days.items()):
        expected, counted = rec.get("expected_cash_vnd"), rec.get("counted_cash_vnd")
        if expected is None or counted is None:
            continue
        var = counted - expected
        if not var:
            continue
        if not has["cash_drawer"]:
            continue
        orders = by_day.get(day, [])
        ev = [f"cash_drawer_daily:{rec.key}"]
        scope = "merchant_day", f"{ix.merchant_id}:{day.isoformat()}"
        if orders:
            # Sandbox reporting anchor only. The economic scope remains this drawer day.
            target = max(orders, key=lambda o: (o.get("customer_payable_vnd") or 0, o.key))
            scope = "order", target.key
            ev.append(f"sales_orders:{target.key}")
        short = var < 0
        bk.add(*scope, "CASH_DRAWER_SHORT" if short else "ENG_CASH_DRAWER_EXCESS", "DX-CASH-01",
               f"cash count differs from expected drawer balance on {day.isoformat()}", ev,
               [(Dim.SHORTFALL if short else Dim.EXCESS, abs(var), "cash_drawer", "counted - expected")], -var,
               obligation=("recover_cash_shortage" if short else "verify_cash_drawer", "store", abs(var), False, True),
               details={"business_date": day, "merchant_day": True, "reported_variance_vnd": rec.get("variance_vnd"),
                        "counted_vnd": counted, "expected_vnd": expected, "computed_variance_vnd": var},
               certainty="record_backed" if short else "provisional", exception=True)


# ---------------------------------------------------------------------------- order states
def _finalize_states(bk: _Book, ix: MatchIndex, states: dict[str, dict], has) -> None:
    prio = {c: i for i, c in enumerate(bk.ctx.engine_config.primary_label_priority)}
    for oid in sorted(ix.orders):
        o = ix.orders[oid]
        st = states[oid]
        fs = bk.by_scope.get(f"order:{oid}", [])
        codes = {f.code for f in fs}
        if "CHARGEBACK" in codes or "CASH_DRAWER_SHORT" in codes:
            if st["money"] not in ("excess",):
                st["money"] = "realized_loss" if not st["unknown"] else st["money"]
        if "ENG_CASH_DRAWER_EXCESS" in codes:
            st["money"] = "excess"
        money = "unknown" if st["unknown"] else (st["money"] or "no_capture")
        exp = None
        if not st["unknown"]:
            exp = 0
            for f in fs:
                if f.is_exception and f.exposure_vnd is not None:
                    exp += f.exposure_vnd
        primary = min((f.code for f in fs), key=lambda c: prio.get(c, len(prio))) if fs else "NONE"
        books_codes = {"FEE_NOT_ACCRUED", "STALE_FEE_SCHEDULE", "COMMISSION_NOT_ACCRUED", "WITHHOLDING_NOT_ACCRUED",
                       "PLATFORM_SUBSIDY_MISSING", "REFUND_NOT_SYNCED", "ENG_BOOKS_MISMATCH"}
        if not has["books"] or oid not in ix.ar_by_order:
            books = "unknown"
        elif codes & books_codes:
            books = "mismatch"
        elif money == "in_transit":
            books = "pending_expected"
        else:
            books = "consistent"
        f = bk.d.expected[oid]
        a = bk.d.actuals[oid]
        verification = "needs_verification" if money == "batch_review" or any(
            x.verification_status != "record_backed" or (x.code.startswith("ENG_") and x.code != "ENG_UNPAID_NO_CAPTURE")
            for x in fs) else "record_backed"
        bk.d.orders.append(OrderState(oid, ix.merchant_id, o.get("channel_code"), f, a.attributed_receipt_vnd, money,
                                      books, primary, exp, st["transit"], st["refund_gross"],
                                      tuple(sorted(x.finding_key for x in fs)), verification, st["recheck"],
                                      st.get("refund_balance")))
