"""Z11 identity, time fences and compare-and-swap helpers."""
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from backend.common.canonical import digest
from backend.shared_state.zones import ZoneStore

ZONE = "Z11"
AUTHOR = "knowledge"
BUSINESS_ZONE = ZoneInfo("Asia/Ho_Chi_Minh")
AsOf = str | date | datetime


def instant(value: AsOf) -> datetime:
    if isinstance(value, str):
        value = date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        return datetime.combine(value, time.max, BUSINESS_ZONE)
    if value.tzinfo is None:
        raise ValueError("as_of must be offset-aware")
    return value


def starts_after(value: str, cutoff: datetime) -> bool:
    if len(value) == 10:
        return date.fromisoformat(value) > cutoff.astimezone(BUSINESS_ZONE).date()
    return instant(value) > cutoff


def expired_at(value: str | None, cutoff: datetime) -> bool:
    if value is None:
        return False
    if len(value) == 10:
        return date.fromisoformat(value) < cutoff.astimezone(BUSINESS_ZONE).date()
    return instant(value) <= cutoff


def identity(prefix: str, *parts: object) -> str:
    return f"{prefix}-{digest(parts)[:24]}"


def save(store: ZoneStore, kind: str, merchant_id: str, key: str, payload: dict,
         expected: int | None = None) -> dict:
    entry = store.get_entry(ZONE, kind, merchant_id, key)
    version = entry["version"] if entry else 0
    previous = entry["payload"] if entry else None
    if expected is None and previous is not None and all(previous.get(name) == value for name, value in payload.items()):
        return previous
    return _write(store, kind, merchant_id, key, payload, version if expected is None else expected)


def _write(store: ZoneStore, kind: str, merchant_id: str, key: str, payload: dict, version: int) -> dict:
    payload = {**payload, "version": version + 1}
    store.put(ZONE, kind, merchant_id, key, payload, AUTHOR, expected_version=version)
    return payload


def effective_at(payload: dict) -> datetime | None:
    """Old outcome items recorded the release cut only in valid_from. Never guess for other records."""
    value = payload.get("_effective_at")
    if (value is None and payload.get("tier") == "observed" and payload.get("created_by") == "resolution"
            and isinstance(payload.get("subject"), dict) and payload["subject"].get("topic") == "case_outcome"):
        value = payload.get("valid_from")
    try:
        return instant(value) if isinstance(value, str) else None
    except ValueError:
        return None


def at_time(store: ZoneStore, kind: str, merchant_id: str, key: str, as_of: AsOf,
            entry: dict | None = None) -> dict | None:
    cutoff = instant(as_of)
    active = entry or store.get_entry(ZONE, kind, merchant_id, key)
    if active is None or (stamp := effective_at(active["payload"])) is None:
        return None
    if stamp <= cutoff:
        return active["payload"]
    # A corrupt revision might have withdrawn the previous one. Do not revive it.
    for row in reversed(store.history(ZONE, kind, merchant_id, key)):
        stamp = effective_at(row["payload"])
        if stamp is None:
            return None
        if stamp <= cutoff:
            return row["payload"]
    return None


def public(payload: dict) -> dict:
    return {name: value for name, value in payload.items() if not name.startswith("_")}
