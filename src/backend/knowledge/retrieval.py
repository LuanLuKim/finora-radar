"""Time-fenced merchant-local knowledge and nearest cases."""
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timezone

from backend.contracts import CaseRef, PatternAlert, SimilarCase
from backend.governance.agreements import records
from .amendments import relevant_versions
from backend.shared_state.errors import DatabaseUnavailable
from backend.shared_state.zones import ZoneStore

from .feedback import right_uses
from .settings import parameter
from .storage import AsOf, ZONE, at_time, effective_at, expired_at, instant, public, starts_after

_TIER_RANK = {"verified": 0, "policy": 1, "observed": 2}
_WEIGHTS = {"code": 35, "partner": 20, "channel": 15, "step": 15, "amount_band": 10, "payout_day": 5}
_READ_ERRORS = (DatabaseUnavailable, OSError, RuntimeError, KeyError, TypeError, ValueError)


def search_knowledge(store: ZoneStore, merchant_id: str, subject: Mapping[str, str | None],
                     as_of: AsOf, limit: int, *, degraded: list[str] | None = None) -> list[dict]:
    """Return usable items only; artifacts are context, never claim evidence."""
    return _search(store, merchant_id, subject, as_of, limit, usable_only=True, degraded=degraded)


def current_knowledge(store: ZoneStore, merchant_id: str, subject: Mapping[str, str | None],
                      as_of: AsOf, limit: int, *, degraded: list[str] | None = None) -> list[dict]:
    """What the shop knows today about data closed at ``as_of``.

    A person confirms or withdraws a lesson after the data was closed, so its state is read at the present moment.
    Its expiry, terms and observed patterns keep the closing date, because they describe that data.
    """
    now = datetime.now(timezone.utc)
    if instant(as_of) >= now:
        return search_knowledge(store, merchant_id, subject, as_of, limit, degraded=degraded)
    rows = [row for row in _search(store, merchant_id, subject, as_of, None, usable_only=True, degraded=degraded)
            if row["tier"] != "verified"]
    rows += _search(store, merchant_id, subject, now, None, usable_only=True, tier="verified", degraded=degraded,
                    expiry_at=instant(as_of))
    return sorted(rows, key=lambda row: (_TIER_RANK[row["tier"]], -row.get("confirmed_uses", 0),
                                             -len(row["subject"]), row["item_id"]))[:max(0, limit)]


def list_items(store: ZoneStore, merchant_id: str, as_of: AsOf, *, status: str | None = None,
               tier: str | None = None, subject: Mapping | None = None,
               degraded: list[str] | None = None) -> list[dict]:
    """Unscoped browsing is separate from an agent's context query."""
    return _search(store, merchant_id, subject, as_of, None, status=status, tier=tier, degraded=degraded)


def _matches(fields: Mapping, requested: Mapping) -> bool:
    # NULL on either side cannot establish that a condition holds.
    return bool(fields) and all(value and requested.get(key) == value for key, value in fields.items())


def _unavailable(degraded: list[str] | None) -> None:
    if degraded is not None and "knowledge" not in degraded:
        degraded.append("knowledge")


def _readable(item: dict, key: str) -> bool:
    """Validate fields shared by the case renderer and ranking, including optional aggregate metadata."""
    counts = item.get("outcome_counts", {})
    return (item.get("item_id") == key and isinstance(item.get("subject"), dict)
            and all(value is None or isinstance(value, str) for value in item["subject"].values())
            and isinstance(item.get("statement"), str) and type(item.get("version")) is int
            and isinstance(item.get("status"), str) and isinstance(item.get("tier"), str)
            and isinstance(counts, dict) and all(type(value) is int for value in counts.values())
            and type(item.get("sample_size", 0)) is int and isinstance(item.get("data_window", {}), dict)
            and isinstance(item.get("median_arrival_business_days"), (int, float, type(None))))


def _search(store: ZoneStore, merchant_id: str, subject: Mapping | None, as_of: AsOf, limit: int | None, *,
            usable_only: bool = False, status: str | None = None, tier: str | None = None,
            degraded: list[str] | None = None, expiry_at: datetime | None = None) -> list[dict]:
    cutoff = instant(as_of)
    ranked = []
    requested = {key: value for key, value in (subject or {}).items() if value}
    if (usable_only or subject is not None) and not requested:
        return []
    if 'step' not in requested and 'first_divergence_step' in requested:
        requested['step'] = requested.pop('first_divergence_step')
    feedback = Counter()
    try:
        for entry in store.list(ZONE, "negative_transfer", merchant_id):
            row = entry["payload"]
            stamp = effective_at(row)
            if stamp is None or not row.get("item_id") or not row.get("item_version"):
                _unavailable(degraded)
                return []  # An unreadable correction might invalidate any item.
            if stamp <= cutoff:
                feedback[row["item_id"], row["item_version"]] += 1
        entries = store.list(ZONE, "item", merchant_id)
        right = right_uses(store, merchant_id, cutoff)
        clauses = records(store, merchant_id) if any(e['payload'].get('tier') == 'verified' for e in entries) else []
    except _READ_ERRORS:
        _unavailable(degraded)
        return []
    for entry in entries:
        try:
            if effective_at(entry["payload"]) is None:
                _unavailable(degraded)
                continue
            item = at_time(store, "item", merchant_id, entry["key"], cutoff, entry)
            if not item or item["merchant_id"] != merchant_id or starts_after(item["valid_from"], cutoff):
                continue
            if not _readable(item, entry["key"]):
                _unavailable(degraded)
                continue
            if expired_at(item.get("valid_to"), expiry_at or cutoff) and item["status"] in {"active", "pending"}:
                item = {**item, "status": "expired", "invalidated_by": "valid_to"}
        except _READ_ERRORS:
            _unavailable(degraded)
            continue
        if (status and item["status"] != status) or (tier and item["tier"] != tier):
            continue
        count = feedback[item["item_id"], item["version"]]
        # Legacy direct notes skipped the pending version even when their author supplied refs.
        unconfirmed_note = item["tier"] == "verified" and (
            item["version"] < 2 or not item.get("source_refs") or not item.get("confirmed_by")
            or item.get("evidence_basis") != "human_confirmed")
        changed = (item['tier'] == 'verified' and item['status'] == 'active' and
                   item.get('_agreement_versions', {}) != relevant_versions(
                       clauses, item['subject'], item.get('source_refs', ())))
        review = bool(count or item.get("needs_review") or unconfirmed_note or changed)
        orphan_outcome = item.get("created_by") == "resolution" and not item["subject"].get("case_key")
        usable = item["status"] == "active" and item["tier"] in _TIER_RANK and not review and not orphan_outcome
        if usable_only and not usable:
            continue
        fields = item["subject"]
        if subject is not None and not _matches(fields, requested):
            continue
        output = {**public(item), "usable_as_context": usable, "needs_review": review,
                  "negative_transfer_count": count}
        if uses := right[item["item_id"], item["version"]]:
            output["confirmed_uses"] = uses
        if changed:
            output['review_reason'] = 'contract_amended'
        if item.get("can_suggest_wait") and (item["tier"] != "observed" or not item.get("independent_receipt_count")):
            output["can_suggest_wait"] = False
        ranked.append((_TIER_RANK.get(item["tier"], len(_TIER_RANK)), -uses, -len(fields), item["item_id"], output))
    return [row[-1] for row in sorted(ranked)][:None if limit is None else max(0, limit)]


def _amount_band(amount: int | None) -> int | None:
    if amount is None:
        return None
    return sum(amount >= edge for edge in (1, 100_000, 500_000, 1_000_000, 5_000_000))


def _features(row: dict) -> dict:
    return {**row, "amount_band": _amount_band(row.get("amount_vnd"))}


def find_similar_cases(store: ZoneStore, merchant_id: str, case_ref: CaseRef | str,
                       as_of: AsOf, k: int | None = None, *, degraded: list[str] | None = None) -> list[SimilarCase]:
    """Rank prior cases by weighted exact matches, never across merchants."""
    if isinstance(case_ref, CaseRef) and case_ref.merchant_id != merchant_id:
        return []
    k = int(parameter("similar_case_k")["value"]) if k is None else k
    if k <= 0:
        return []
    try:
        view = at_time(store, "release_view", merchant_id, "current", as_of)
        if not view:
            return []
        return _rank_cases(view, case_ref, k)
    except _READ_ERRORS:
        _unavailable(degraded)
        return []


def _rank_cases(view: dict, case_ref: CaseRef | str, k: int) -> list[SimilarCase]:
    key = case_ref.case_key if isinstance(case_ref, CaseRef) else case_ref
    current = [row for row in view.get("cases", ()) if row["case_key"] == key]
    if not current:
        return []
    if isinstance(case_ref, CaseRef) and case_ref.release_id != view["release_id"]:
        return []
    target_days = [row["day"] for row in current]
    target = [_features(row) for row in current]
    ranked: dict[str, SimilarCase] = {}
    outcomes = {(row["case_key"], row["order_id"], row["code"]): row for row in view.get("historical_cases", ())}
    for row in view["cases"]:
        if row["is_exception"]:
            outcomes.setdefault((row["case_key"], row["order_id"], row["code"]), {
                **row, "outcome": {"kind": "still_open", "days_to_resolve": None,
                                   "observed_by_as_of": instant(view["_effective_at"]).date().isoformat(),
                                   "source_refs": row["source_refs"], "resolution_proven": False},
            })
    for candidate in outcomes.values():
        case_key = candidate["case_key"]
        if case_key == key or candidate["day"] >= min(target_days):
            continue
        features = _features(candidate)
        matches = [[name for name in _WEIGHTS if features.get(name) is not None
                    and features.get(name) == row.get(name)] for row in target
                   if all(features.get(name) and features[name] == row.get(name)
                          for name in ("code", "partner", "channel"))
                   and all(features.get(name) == row.get(name)
                           for name in ("step", "customer_money", "store_id", "method", "rail"))]
        if not matches:
            continue
        matched = max(matches, key=lambda fields: sum(_WEIGHTS[field] for field in fields))
        score = sum(_WEIGHTS[field] for field in matched) / sum(_WEIGHTS.values())
        if score and (case_key not in ranked or score > ranked[case_key].score):
            ranked[case_key] = SimilarCase(case_key, score, matched, candidate["outcome"])
    return sorted(ranked.values(), key=lambda row: (-row.score, row.case_key))[:k]


def list_alerts(store: ZoneStore, merchant_id: str, as_of: AsOf) -> list[PatternAlert]:
    view = at_time(store, "release_view", merchant_id, "current", as_of)
    if not view:
        return []
    alerts = []
    for row in view["alerts"]:
        escalation = at_time(store, "alert_escalation", merchant_id, row["alert_id"], as_of)
        alerts.append(PatternAlert.from_dict({**row, "escalated_to_owner_by": escalation["actor"] if escalation else None}))
    return alerts


def profile_at(store: ZoneStore, merchant_id: str, as_of: AsOf | None = None) -> dict | None:
    view = (at_time(store, "release_view", merchant_id, "current", as_of) if as_of is not None
            else store.get(ZONE, "release_view", merchant_id, "current"))
    if not view:
        return None
    # Z8 is a versioned owner edit stream. A later edit must never appear in an earlier profile.
    context = store.get_entry("Z8", "owner_context", merchant_id, "current")
    if context and as_of is not None:
        cutoff = instant(as_of)
        if instant(context["created_at"]) > cutoff:
            history = store.history("Z8", "owner_context", merchant_id, "current")
            context = next((row for row in reversed(history) if instant(row["created_at"]) <= cutoff), None)
    ref = f'Z8:owner_context:current@{context["version"]}' if context else None
    return {**view["profile"], "version": view["version"], "context_ref": ref}
