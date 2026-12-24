"""Harvest policy facts and dated evidence from engine replay."""
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date, datetime, time
from pathlib import Path
from statistics import median

from backend.contracts import KnowledgeItem
from backend.data_integration.time_slice import slice_snapshot
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.engine import evaluate
from backend.financial_intelligence.model import FinancialStateRelease, RunMode
from backend.policy_catalog.partners import load_partner_profiles
from backend.policy_catalog.playbooks import load_playbooks
from backend.financial_intelligence.receipt_evidence import incremental_receipts

from .cohort import CaseObservation, observations
from .profile import active_contracts, contract_source
from .settings import dataset_root
from .storage import identity


def policy_item(ctx: EvaluationContext, subject: dict[str, str | None], statement: str,
                refs: list[str], valid_from: str, valid_to: str | None = None, *, undated: bool = False) -> dict:
    key = identity("KNW", "policy", ctx.merchant_id, subject, refs, statement,
                   None if undated else valid_from, valid_to)
    return KnowledgeItem(key, ctx.merchant_id, "policy", subject, statement, "policy_source", refs,
                         "knowledge", None, "active", 0, valid_from, valid_to).to_dict()


def contract_items(ctx: EvaluationContext, as_of: datetime) -> list[dict]:
    result = []
    for term in active_contracts(ctx, as_of):
        sla = ctx.policy.sla.get((term.provider_code, term.method_code))
        subject = {"partner": term.provider_code, "method": term.method_code, "rail": term.rail_code}
        refs = [contract_source(term)]
        statement = (f"{term.provider_code}/{term.method_code}/{term.rail_code}: "
                     f"payout T+{term.sla_business_days} business days, cutoff {term.cutoff_hour}:00 local; "
                     f"fee {term.percent_bps} bps + {term.fixed_fee_vnd} VND, "
                     f"commission {term.commission_bps} bps, payment fee {term.payment_fee_bps} bps, "
                     f"withholding {term.withholding_bps} bps.")
        if sla:
            refs.append(f"sla_policies:{term.provider_code}|{term.method_code}")
            statement += f" SLA grace: {sla.grace_business_days} business days."
        result.append(policy_item(ctx, subject, statement, refs, term.effective_from.isoformat(),
                                  term.effective_to.isoformat() if term.effective_to else None))
    return result


def catalog_items(ctx: EvaluationContext, as_of: datetime, dataset: str | Path | None) -> list[dict]:
    """Join sandbox process metadata to only the merchant's pinned C12 subjects."""
    root = dataset_root(dataset)
    try:
        playbooks = load_playbooks(root)
        partners = load_partner_profiles(root)
    except FileNotFoundError:
        return []
    result = []
    for code, root_cause in sorted(ctx.policy.root_causes.items()):
        playbook = playbooks.get(code)
        if not playbook or playbook["default_action_vi"] != root_cause.default_action_vi:
            continue
        checks = ", ".join(playbook["preconditions"])
        evidence = ", ".join(playbook["evidence_checklist"])
        steps = " ".join(step["instruction"] for step in playbook["steps"])
        statement = f"Playbook {code}: {steps}"
        if checks:
            statement += f" Preconditions: {checks}."
        if evidence:
            statement += f" Evidence: {evidence}."
        if playbook["prohibitions"]:
            statement += f" Prohibitions: {', '.join(playbook['prohibitions'])}."
        refs = [f"{playbook['sources'][0]}#{code}", *playbook["sources"][1:]]
        result.append(policy_item(ctx, {"code": code}, statement, refs, as_of.isoformat(), undated=True))
    for term in active_contracts(ctx, as_of):
        partner = partners.get((term.provider_code, term.method_code))
        if not partner or term.rail_code not in partner.rails:
            continue
        subject = {"partner": term.provider_code, "method": term.method_code, "rail": term.rail_code,
                   "topic": "partner_process"}
        statement = (f"Sandbox partner process: {partner.claim_unit}; reference fields: "
                     f"{', '.join(partner.required_ids) or 'unknown'}. Claim window: {partner.claim_window}; "
                     f"response expectation: {partner.response_expectation}.")
        result.append(policy_item(ctx, subject, statement, [contract_source(term)], term.effective_from.isoformat(),
                                  term.effective_to.isoformat() if term.effective_to else None))
    return result


def replay(ctx: EvaluationContext, cutoff: datetime) -> tuple[EvaluationContext, FinancialStateRelease]:
    snapshot = slice_snapshot(ctx.snapshot, cutoff)
    policy = replace(ctx.policy, contracts=tuple(term for term in ctx.policy.contracts
                                                 if term.effective_from <= cutoff.date()))
    historical = replace(ctx, snapshot=snapshot, policy=policy, as_of=cutoff, run_mode=RunMode.REPLAY,
                         previous_release=None, verification_inputs=(), outcome_evidence_inputs=(),
                         governance_decisions=())
    return historical, evaluate(historical)


def historical_cohort(ctx: EvaluationContext, release: FinancialStateRelease, as_of: datetime,
                      horizon: date, *, verified_history: tuple[dict, ...] = ()
                      ) -> tuple[list[CaseObservation], dict[tuple[str, str, str], dict]]:
    if as_of.date() < horizon:
        return [], {}
    cutoff = min(datetime.combine(horizon, time.max, as_of.tzinfo), as_of)
    historical, baseline = replay(ctx, cutoff)
    rows = [row for row in observations(historical, baseline) if row.is_exception]
    outcomes = _outcomes(ctx, baseline, release, rows, cutoff.date(), as_of.date(), verified_history)
    return rows, outcomes


def observation_key(row: CaseObservation) -> tuple[str, str, str]:
    return row.case_key, row.order_id or "", row.code


def _outcomes(ctx: EvaluationContext, baseline: FinancialStateRelease, release: FinancialStateRelease,
              rows: list[CaseObservation], horizon: date, as_of: date, verified_history: tuple[dict, ...] = ()
              ) -> dict[tuple[str, str, str], dict]:
    states = {state.order_id: state for state in release.orders}
    old_states = {state.order_id: state for state in baseline.orders}
    current_findings = {item.finding_key: item for item in release.findings}
    open_orders = {current_findings[key].scope_id for item in release.obligations if item.status == 'open'
                   and item.amount_vnd != 0 for key in item.finding_keys if key in current_findings}
    historic_ids = defaultdict(set)
    for finding in baseline.findings:
        historic_ids[finding.scope_id, finding.code].update(finding.obligation_ids)
    result = {}
    for row in rows:
        order_id = row.order_id or ""
        state = states.get(order_id)
        outcome = {"kind": "still_open", "days_to_resolve": None, "observed_by_as_of": as_of.isoformat(),
                   "source_refs": [], "resolution_proven": False}
        if state and order_id not in open_orders and row.amount_vnd and row.amount_vnd > 0:
            ids = historic_ids[order_id, row.code]
            history = [event for event in verified_history if ids and event.get('simulated') is False
                       and event.get('case_key') == row.case_key and event.get('origin_code') == row.code
                       and event.get('amount_vnd') == row.amount_vnd and set(event.get('obligation_ids', ())) == ids
                       and event.get('evidence_refs') and horizon < datetime.fromisoformat(event['as_of']).date() <= as_of]
            if row.code in {'SETTLEMENT_LATE', 'COD_NOT_REMITTED', 'PROVIDER_HOLD'} and state.money_state == 'received':
                amount, dates, refs = incremental_receipts(
                    ctx, release, {order_id}, horizon, as_of, row.partner, historical=True)
            else:
                amount, dates, refs = 0, set(), ()
            if history:
                event = min(history, key=lambda item: item['as_of'])
                kind = {'self_arrived': 'self_arrived_after_days', 'attributed_recovery': 'partner_adjusted'}.get(
                    event.get('attribution'), 'verified_unattributed')
                arrival = (datetime.fromisoformat(event['effective_at']).date() if event.get('effective_at')
                           else max(dates) if dates else None)
                due = old_states[order_id].expected.due_with_grace or horizon
                outcome.update(kind=kind, resolution_proven=True, source_refs=event['evidence_refs'])
                if arrival:
                    outcome.update(event_date=arrival.isoformat(),
                                   days_to_resolve=max(0, ctx.policy.calendar.business_days_between(due, arrival)))
            elif dates and amount >= row.amount_vnd:
                outcome.update(kind='later_receipt_unattributed', event_date=max(dates).isoformat(),
                               source_refs=list(refs))
        result[observation_key(row)] = outcome
    return result


def observed_items(ctx: EvaluationContext, baseline_rows: list[CaseObservation], outcomes: dict,
                   as_of: datetime, horizon: date, min_sample: int) -> list[dict]:
    grouped: dict[tuple, dict[tuple[str, str, str], CaseObservation]] = defaultdict(dict)
    for row in baseline_rows:
        grouped[tuple(row.subject.items())][observation_key(row)] = row
    result = []
    for fields, members in grouped.items():
        subject = dict(fields)
        sample = [outcomes[key] for key in members]
        counts = Counter(row["kind"] for row in sample)
        # A batch split across orders or replayed evidence is a single observation, not independent support.
        receipts = {}
        seen_refs = set()
        for key in sorted(members):
            row = outcomes[key]
            refs = set(row["source_refs"])
            case = members[key]
            if (row["kind"] != "self_arrived_after_days" or not row["resolution_proven"]
                    or row["days_to_resolve"] is None or not refs or refs & seen_refs
                    or case.customer_money or case.case_key in receipts):
                continue
            seen_refs.update(refs)
            receipts[case.case_key] = row["days_to_resolve"]
        delays = list(receipts.values())
        size = len(sample)
        statement = (f"Observed {len(delays)}/{size} dated independent receipts, "
                     f"{counts['partner_adjusted']} partner adjustments, and "
                     f"{size - sum(row['resolution_proven'] for row in sample)} with no evidenced resolution by {as_of.date()}.")
        if delays:
            statement += f" Median observed delay: {median(delays):g} business days after grace."
        if len(delays) < min_sample:
            statement += " Small sample; not a basis for waiting."
        refs = sorted({ref for row in members.values() for ref in row.source_refs}
                      | {ref for row in sample for ref in row["source_refs"]})
        key = identity("KNW", "observed", ctx.merchant_id, subject, horizon)
        item = KnowledgeItem(key, ctx.merchant_id, "observed", subject, statement, "record_backed", refs,
                             "knowledge", None, "active", 0, as_of.isoformat()).to_dict()
        result.append({**item, "sample_size": size, "data_window": {"baseline": horizon.isoformat(),
                        "through": as_of.isoformat()}, "outcome_counts": dict(counts),
                       "median_arrival_business_days": median(delays) if delays else None,
                       "independent_receipt_count": len(delays),
                       "can_suggest_wait": len(delays) >= min_sample and bool(subject.get("partner"))})
    return sorted(result, key=lambda item: item["item_id"])
