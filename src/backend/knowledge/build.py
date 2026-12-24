"""Publish a merchant-local C14 view without blocking the C02 release."""
from dataclasses import asdict
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from backend.common.canonical import to_plain
from backend.governance.agreements import records
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease
from backend.shared_state.zones import ZoneStore

from .alerts import detect_alerts
from .cohort import observations
from .harvest import catalog_items, contract_items, historical_cohort, observation_key, observed_items, replay
from .lifecycle import expire_due, expire_on_policy_change
from .profile import build_profile, policy_dependencies
from .settings import parameter
from .storage import AsOf, ZONE, effective_at, identity, instant, save


def _day_end(value: AsOf, ctx: EvaluationContext) -> datetime:
    zone = ZoneInfo(ctx.snapshot.timezone)
    if isinstance(value, str) and len(value) == 10:
        value = date.fromisoformat(value)
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime.combine(value, time.max, zone)
    return instant(value).astimezone(zone)


def build_knowledge(store: ZoneStore, ctx: EvaluationContext, release: FinancialStateRelease, as_of: AsOf, *,
                    dataset: str | Path | None = None) -> dict:
    """Return degraded rather than rolling back or masking a valid financial release."""
    try:
        return _build(store, ctx, release, _day_end(as_of, ctx), dataset)
    except Exception as exc:
        return {"status": "degraded", "merchant_id": ctx.merchant_id, "reason": type(exc).__name__}


def _build(store: ZoneStore, ctx: EvaluationContext, release: FinancialStateRelease, requested: datetime,
           dataset: str | Path | None) -> dict:
    mid = ctx.merchant_id
    if release.merchant_id != mid or ctx.policy.merchant_id != mid:
        raise PermissionError("release and policy must belong to the merchant")
    if (release.input_versions.get("policy_id") != ctx.policy.policy_id
            or release.input_versions.get("snapshot_digest") != ctx.snapshot.snapshot_digest):
        raise ValueError("release does not match the pinned snapshot and policy")
    release_time = instant(release.as_of).astimezone(requested.tzinfo)
    cutoff = min(requested, release_time)
    verified_history = tuple(row['attributes'] for row in store.outbox(mid, 'CaseOutcomeRecorded')
                             if row['attributes'].get("simulated") is False
                             and row['attributes'].get("evidence_refs")
                             and instant(row['attributes']['as_of']) <= cutoff)
    amendments = sorted((row['agreement_id'], row['version']) for row in records(store, mid)
                        if row['status'] == 'approved')
    key = identity("KBUILD", "scoped-v4", release.release_id, cutoff.isoformat(), verified_history, amendments)
    previous = store.get(ZONE, "release_view", mid, "current")
    if previous and previous["build_key"] == key:
        return _publish(store, mid, previous)
    if previous and instant(previous["_effective_at"]) > cutoff:
        return {"status": "stale", "merchant_id": mid, "release_id": release.release_id}
    if cutoff < release_time:
        ctx, release = replay(ctx, cutoff)
    case_rows = observations(ctx, release)
    horizon = date.fromisoformat(str(parameter("history_cutoff", ctx.policy)["value"]))
    historical, outcomes = historical_cohort(ctx, release, cutoff, horizon, verified_history=verified_history)
    items = contract_items(ctx, cutoff) + catalog_items(ctx, cutoff, dataset)
    observations_items = observed_items(ctx, historical, outcomes, cutoff, horizon, 3)
    items.extend(observations_items)
    alerts = detect_alerts(mid, case_rows, {state.order_id: state.channel_code for state in release.orders},
                           cutoff.date(), ctx.policy.policy_id, policy=ctx.policy)
    dependencies = policy_dependencies(ctx, cutoff)
    profile = build_profile(ctx, release, cutoff)
    if previous:
        old = previous["_policy_dependencies"]
        changed = [(dependencies.get(scope) or old[scope])["subject"] for scope in sorted(set(dependencies) | set(old))
                   if dependencies.get(scope) != old.get(scope)]
        expire_on_policy_change(store, mid, ctx.policy.policy_id,
                                changed_subjects=changed, as_of=cutoff, build_key=key)
        # A newly scoped cohort must not leave its former, broader aggregate in agent searches.
        active_ids = {item["item_id"] for item in observations_items}
        for entry in store.list(ZONE, "item", mid):
            prior = entry["payload"]
            if (prior.get("tier") == "observed" and prior.get("created_by") == "knowledge"
                    and prior.get("status") == "active" and entry["key"] not in active_ids
                    and (stamp := effective_at(prior)) and stamp <= cutoff):
                save(store, "item", mid, entry["key"], {**prior, "status": "superseded",
                     "_effective_at": cutoff.isoformat()}, entry["version"])
    expire_due(store, mid, cutoff)
    for item in items:
        existing = store.get(ZONE, "item", mid, item["item_id"])
        if existing and existing["status"] == "expired" and item["tier"] == "observed":
            continue
        if existing and item["tier"] == "policy" and existing["status"] == "active":
            continue
        payload = {**item, "_effective_at": cutoff.isoformat(), "_policy_version": ctx.policy.policy_id,
                   "_build_key": key}
        payload.pop("version")
        save(store, "item", mid, item["item_id"], payload)
    view = save(store, "release_view", mid, "current", to_plain({
        "build_key": key, "release_id": release.release_id, "profile": profile, "alerts": alerts,
        "cases": [asdict(row) for row in case_rows],
        "historical_cases": [{**asdict(row), "outcome": outcomes[observation_key(row)]} for row in historical],
        "_policy_dependencies": dependencies, "_effective_at": cutoff.isoformat(),
    }), previous["version"] if previous else 0)
    return _publish(store, mid, view)


def _publish(store: ZoneStore, merchant_id: str, view: dict) -> dict:
    key = view["build_key"]
    if not any(event["attributes"].get("build_key") == key
               for event in store.outbox(merchant_id, "KnowledgeUpdated")):
        store.emit("KnowledgeUpdated", merchant_id, [view["release_id"]],
                   {"version": view["version"], "build_key": key, "as_of": view["_effective_at"]})
    return {"status": "ok", "merchant_id": merchant_id, "release_id": view["release_id"], "version": view["version"]}
