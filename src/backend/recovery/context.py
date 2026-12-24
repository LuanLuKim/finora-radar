"""Bind recovery inputs to a merchant's C02 release."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime

from backend.contracts import CaseRef, TraceStep
from backend.contracts.cases import case_order_ids, case_refs, case_trace, contested_refs
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.forecast import first_overdue_date
from backend.financial_intelligence.model import FinancialStateRelease, Finding, Obligation, OrderState
from backend.investigation.remittance import scan_cod


@dataclass(frozen=True)
class RecoveryContext:
    ref: CaseRef
    findings: tuple[Finding, ...]
    obligations: tuple[Obligation, ...]
    orders: tuple[OrderState, ...]
    trace: tuple[TraceStep, ...]
    cut: datetime
    recheck_on: date | None
    contested_refs: frozenset[str]
    cod_checks: tuple = ()

    @property
    def order_ids(self) -> list[str]:
        return [order.order_id for order in self.orders]


def bind_context(ctx: EvaluationContext, release: FinancialStateRelease, case_key: str) -> RecoveryContext:
    if ctx.merchant_id != release.merchant_id:
        raise PermissionError('release outside merchant scope')
    cut = datetime.fromisoformat(release.as_of)
    if (not release.may_activate or ctx.as_of != cut or
            release.input_versions.get('policy_id') != ctx.policy.policy_id or
            release.input_versions.get('snapshot_digest') != ctx.snapshot.snapshot_digest):
        raise ValueError('current release and evaluation context must match')
    ref = next((ref for ref in case_refs(release) if ref.case_key == case_key), None)
    if ref is None:
        raise KeyError('unknown case')
    keys = set(ref.finding_keys)
    ids = set(ref.obligation_ids)
    findings = tuple(item for item in release.findings if item.finding_key in keys)
    obligations = tuple(item for item in release.obligations if item.obligation_id in ids)
    order_ids = set(case_order_ids(ref, release))
    orders = tuple(sorted((item for item in release.orders if item.order_id in order_ids),
                          key=lambda order: order.order_id))
    if any(item.merchant_id != ref.merchant_id for item in (*findings, *obligations, *orders)):
        raise PermissionError('case evidence outside merchant scope')
    trace = tuple(case_trace(ctx, release, case_key))
    if not ref.first_divergence_step:
        ref = replace(ref, first_divergence_step=next((step.step for step in trace if step.status == 'diverged'), None))
    rechecks = [first_overdue_date(order.expected.due_with_grace) if order.expected.due_with_grace else order.recheck_on
                for order in orders if order.recheck_on or order.expected.due_with_grace]
    checks = tuple(scan_cod(ctx, release, f) for f in findings if f.code == 'COD_NOT_REMITTED')
    return RecoveryContext(ref, findings, obligations, orders, trace, cut, min(rechecks, default=None),
                           contested_refs(release), checks)
