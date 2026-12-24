"""C02 core entry point: ``evaluate(context) -> FinancialStateRelease``.

Pipeline: capabilities (Input Requirement Matrix) -> S01 matching -> S02/S03/S04
diagnosis -> S05 tasks -> S06 metrics -> Integrity Gate -> release identity and
event intents. Pure function of its inputs: no clock, no randomness, no I/O.
"""
from __future__ import annotations

from backend.common.canonical import digest, to_plain

from .analytics import compute_metrics
from .context import EvaluationContext, assess_capabilities
from .diagnosis import diagnose
from .integrity import check_integrity
from .matching import MatchIndex, build_index
from .model import FinancialStateRelease, IntegrityFailure, RunMode
from .outcomes import close_outcomes
from .verification import build_tasks


def _release_id(ctx: EvaluationContext) -> str:
    prev = getattr(ctx.previous_release, "release_id", None)
    return "REL-" + digest({
        "snapshot_digest": ctx.snapshot.snapshot_digest or ctx.snapshot.semantic_digest,
        "semantic_digest": ctx.snapshot.semantic_digest,
        "policy_id": ctx.policy.policy_id,
        "engine_config": ctx.engine_config.as_dict(),
        "engine_version": ctx.engine_version,
        "as_of": ctx.as_of.isoformat(),
        "merchant_id": ctx.merchant_id,
        "run_mode": ctx.run_mode.value,
        "previous_release_id": prev,
        "verification_inputs": to_plain(ctx.verification_inputs),
        "outcome_evidence_inputs": to_plain(ctx.outcome_evidence_inputs),
        "governance_decisions": to_plain(ctx.governance_decisions),
    })[:24]


def _event_intents(ctx: EvaluationContext, release_id: str, findings, tasks) -> list[dict]:
    if ctx.run_mode is not RunMode.CURRENT:
        return []          # REPLAY reproduces, RESTATEMENT is labelled: neither emits lifecycle events
    prev = ctx.previous_release
    prev_f = {f.finding_key: f.version for f in getattr(prev, "findings", [])}
    prev_t = {t.task_key: t.task_version for t in getattr(prev, "verification_tasks", [])}
    out = [{"event": "FindingsPublished", "merchant_id": ctx.merchant_id, "release_id": release_id,
            "finding_count": len(findings)}]
    changed = sorted(f.finding_key for f in findings if prev_f.get(f.finding_key) != f.version)
    gone = sorted(set(prev_f) - {f.finding_key for f in findings})
    if prev is not None and (changed or gone):
        out.append({"event": "FindingChanged", "merchant_id": ctx.merchant_id, "release_id": release_id,
                    "changed": changed, "withdrawn": gone})
    new_tasks = sorted(t.task_key for t in tasks if prev_t.get(t.task_key) != t.task_version)
    if new_tasks:
        out.append({"event": "VerificationRequired", "merchant_id": ctx.merchant_id, "release_id": release_id,
                    "task_keys": new_tasks})
    return out


def _traces(diag) -> list[dict]:
    out = []
    for f in diag.findings:
        tr = {"finding_key": f.finding_key, "rule_id": f.rule_id, "evidence": list(f.evidence),
              "assumptions": list(f.assumptions)}
        if f.scope_type == "order":
            e = diag.expected[f.scope_id]
            a = diag.actuals[f.scope_id]
            tr["inputs"] = {"contract_id": e.contract_id, "rail_code": e.rail_code, "rail_basis": e.rail_basis,
                            "time_basis": e.time_basis, "paid_amount_vnd": e.paid_amount_vnd,
                            "expected_components": e.components, "actual_components": a.components(),
                            "expected_payout_date": e.expected_payout_date, "due_with_grace": e.due_with_grace}
        out.append(tr)
    return out


def index_context(ctx: EvaluationContext) -> MatchIndex:
    """Match this evaluation's records into a fresh index; the snapshot is only read."""
    return build_index(ctx.snapshot, frozenset(c.provider_code for c in ctx.policy.contracts), ctx.engine_config)


def evaluate(ctx: EvaluationContext) -> FinancialStateRelease:
    snap, policy = ctx.snapshot, ctx.policy
    caps = assess_capabilities(snap, ctx.as_of_date)
    ix = index_context(ctx)
    diag = diagnose(ctx, policy, ix, caps)
    tasks = build_tasks(ctx.merchant_id, ix, diag, caps)
    metrics = compute_metrics(ix, diag, policy, ctx.as_of_date)

    violations = check_integrity(snap, ix, diag)
    if violations:
        raise IntegrityFailure(violations)

    rid = _release_id(ctx)
    findings = sorted(diag.findings, key=lambda f: f.finding_key)
    release = FinancialStateRelease(
        release_id=rid, run_mode=ctx.run_mode, may_activate=ctx.run_mode is RunMode.CURRENT,
        as_of=ctx.as_of.isoformat(), merchant_id=ctx.merchant_id,
        input_versions={"snapshot_digest": snap.snapshot_digest, "semantic_digest": snap.semantic_digest,
                        "snapshot_version": snap.snapshot_version, "policy_id": policy.policy_id,
                        "engine_version": ctx.engine_version,
                        "previous_release_id": getattr(ctx.previous_release, "release_id", None)},
        orders=sorted(diag.orders, key=lambda s: s.order_id),
        findings=findings,
        obligations=sorted(diag.obligations, key=lambda o: o.obligation_id),
        bank_lines=sorted(ix.bank_class.values(), key=lambda c: c.statement_line.key),
        allocations=sorted(ix.allocations, key=lambda a: (a.layer, str(a.source), str(a.target))),
        links=sorted(ix.links, key=lambda l: (l.relation, str(l.source), str(l.target), l.status)),
        impact_items=sorted(diag.impacts, key=lambda i: i.impact_key),
        verification_tasks=tasks, metrics=metrics,
        coverage={k: {"status": c.status.value, "reasons": list(c.reasons)} for k, c in sorted(snap.coverage.items())},
        capabilities={k: {"available": c.available, "reasons": list(c.reasons)} for k, c in sorted(caps.items())},
        integrity={"status": "passed", "violations": []},
        event_intents=_event_intents(ctx, rid, findings, tasks),
        traces=_traces(diag),
    )
    release.event_intents.extend(close_outcomes(ctx, release, diag))
    return release
