"""Code-only pattern detection on merchant-local engine observations."""
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from math import sqrt
from typing import Literal

from backend.common.canonical import digest
from backend.contracts import PatternAlert
from backend.governance.audit import record_audit
from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.policy_catalog import PolicySnapshot
from backend.shared_state.zones import ZoneStore

from .cohort import CaseObservation
from .settings import parameter
from .storage import ZONE, save

AlertType = Literal["recurring", "channel_concentration", "major_incident"]


def _incidents(rows: Sequence[CaseObservation]) -> tuple[int, int, list[str]]:
    """Join aliases via case or source batch. Count distinct C02 impacts even within one batch."""
    parent = {}

    def root(key):
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    batches = set()
    for row in rows:
        case = root(("case", row.case_key))
        for batch in row.batch_ids:
            parent[root(("batch", batch))] = case
            batches.add(batch)
    groups = defaultdict(list)
    for row in rows:
        groups[root(("case", row.case_key))].append(row)
    amounts = {}
    for incident, members in groups.items():
        # A case amount is an aggregate. Never add it on top of the impacts it represents.
        parts = [part for row in members for part in row.impact_amounts]
        if not parts:
            amounts[incident] = max(abs(row.amount_vnd or 0) for row in members)
        for key, amount in parts:
            amounts[key] = max(amounts.get(key, 0), amount)
    return len(groups), sum(amounts.values()), sorted(batches)


def wilson_lower(successes: int, total: int, z: float | None = None) -> float:
    if total <= 0 or successes < 0 or successes > total:
        raise ValueError("invalid Wilson sample")
    if z is None:
        z = float(parameter("concentration_wilson_z")["value"])
    ratio = successes / total
    return max(0.0, (ratio + z**2 / (2 * total) - z * sqrt((ratio * (1 - ratio) + z**2 / (4 * total)) / total))
               / (1 + z**2 / total))


def detect_alerts(merchant_id: str, rows: Sequence[CaseObservation], orders: Mapping[str, str],
                  as_of: date, policy_version: str, *, policy: PolicySnapshot | None = None) -> list[PatternAlert]:
    """Count independent incidents for recurrence and unique orders for channel rates."""
    recurring_count = int(parameter("recurring_min_cases", policy)["value"])
    recurring_days = int(parameter("recurring_window_days", policy)["value"])
    channel_min_orders = int(parameter("concentration_min_n", policy)["value"])
    z = float(parameter("concentration_wilson_z", policy)["value"])
    major_vnd = int(parameter("major_amount_vnd", policy)["value"])
    include_customer = parameter("major_includes_customer_money", policy)["value"] is True
    if min(recurring_count, recurring_days, channel_min_orders, major_vnd, z) <= 0:
        raise ValueError("C12 alert thresholds must be positive")
    alerts: list[PatternAlert] = []
    as_of_iso = as_of.isoformat()
    first_day = (as_of - timedelta(days=recurring_days - 1)).isoformat()
    exceptions = [row for row in rows if row.is_exception and row.day <= as_of_iso]

    def add(kind: AlertType, subject: dict[str, str | None], members: Sequence[CaseObservation],
            metric: dict, threshold: dict, *parameter_names: str) -> None:
        keys = sorted({row.case_key for row in members})
        alert_id = "ALT-" + digest([merchant_id, kind, subject, keys])[:24]
        refs = sorted({ref for row in members for ref in row.source_refs})
        provenance = {name: parameter(name, policy) for name in parameter_names}
        alerts.append(PatternAlert(
            alert_id, merchant_id, kind, subject, keys, {**metric, "finding_refs": refs},
            {**threshold, "policy_version": policy_version, "parameters": provenance}, as_of_iso,
        ))

    recent_groups: dict[tuple[str, str, str], list[CaseObservation]] = defaultdict(list)
    by_channel: dict[str, list[CaseObservation]] = defaultdict(list)
    by_case: dict[str, list[CaseObservation]] = defaultdict(list)
    for row in exceptions:
        by_case[row.case_key].append(row)
        if row.order_id in orders:
            by_channel[orders[row.order_id]].append(row)
        if row.day >= first_day and row.owner and row.step:
            recent_groups[row.code, row.owner, row.step].append(row)

    def major(members: list[CaseObservation], subject: dict[str, str | None], amount: int) -> bool:
        customer = any(row.customer_money for row in members)
        if amount < major_vnd and not (include_customer and customer):
            return False
        add("major_incident", subject, members, {"amount_vnd": amount, "customer_money": customer},
            {"min_vnd": major_vnd, "or_customer_money": include_customer},
            "major_amount_vnd", "major_includes_customer_money")
        return True

    for case_key, members in sorted(by_case.items()):
        codes = {row.code for row in members}
        major(members, {"case_key": case_key, "code": next(iter(codes)) if len(codes) == 1 else None},
              max(row.amount_vnd or 0 for row in members))
    for (code, owner, step), members in sorted(recent_groups.items()):
        count, total, batches = _incidents(members)
        subject = {"code": code, "responsible_party": owner, "step": step}
        if count >= recurring_count:
            add("recurring", subject, members, {"case_count": count, "window_start": first_day,
                                                "batch_ids": batches, "amount_vnd": total},
                {"min_cases": recurring_count, "window_days": recurring_days},
                "recurring_min_cases", "recurring_window_days")
        if count > 1:
            major(members, subject, total)

    if orders:
        overall = len({row.order_id for rows in by_channel.values() for row in rows}) / len(orders)
        for channel, total in sorted(Counter(orders.values()).items()):
            members = by_channel[channel]
            count = len({row.order_id for row in members})
            bound = wilson_lower(count, total, z)
            if total >= channel_min_orders and bound > overall:
                add("channel_concentration", {"channel": channel}, members,
                    {"orders": total, "exception_orders": count, "wilson_lower": bound, "merchant_rate": overall},
                    {"min_orders": channel_min_orders, "wilson_z": z, "comparison": "merchant_rate"},
                    "concentration_min_n", "concentration_wilson_z", "concentration_rule")
    return sorted(alerts, key=lambda alert: (alert.type, alert.alert_id))


def escalate(store: ZoneStore, principal: Principal, alert_id: str, *,
             merchant_id: str | None = None) -> PatternAlert:
    if not isinstance(principal, Principal):
        raise PermissionError("a named human principal is required")
    scope = (merchant_id,) if merchant_id is not None else tuple(principal.roles)
    for mid in scope:
        role = require(principal, mid, "read")
        view = store.get(ZONE, "release_view", mid, "current")
        alert = next((row for row in view["alerts"] if row["alert_id"] == alert_id), None) if view else None
        if alert is None:
            continue
        if role != "accountant":
            raise PermissionError("only an accountant can escalate an alert to the owner")
        existing = store.get(ZONE, "alert_escalation", mid, alert_id)
        if existing:
            return PatternAlert.from_dict({**alert, "escalated_to_owner_by": existing["actor"]})
        with store.transaction(mid):
            save(store, "alert_escalation", mid, alert_id,
                 {"actor": principal.account_id, "_effective_at": datetime.now(timezone.utc).isoformat()}, 0)
            record_audit(store, mid, principal, "EscalateAlert", alert_id, {"type": alert["type"]})
        return PatternAlert.from_dict({**alert, "escalated_to_owner_by": principal.account_id})
    raise KeyError("active alert not found")
