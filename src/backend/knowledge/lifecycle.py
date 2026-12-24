"""Versioned human confirmation and scoped knowledge invalidation."""
from collections.abc import Collection, Mapping
from datetime import datetime, timezone
import re

from backend.agents.pii import mask_narrative, mask_pii
from backend.shared_state.errors import VersionConflict
from backend.contracts import HumanDisposition, KnowledgeItem
from backend.governance.audit import record_audit
from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.shared_state.zones import ZoneStore
from .amendments import pin

from .storage import AsOf, ZONE, at_time, effective_at, expired_at, identity, instant, public, save, starts_after

_SUBJECT_FIELDS = frozenset({"channel", "partner", "code", "fee_type", "account", "step", "method", "rail",
                             "topic", "category", "store_id", "case_key"})
_REF = re.compile(r"[A-Za-z0-9_:./@#|+-]{1,256}")
_OWNER_TOPICS = frozenset({"business_context", "goal", "constraint", "channel_decision"})
_CONSENT_TOPICS = frozenset({"consent", "financing_share", "bank_service_offer"})


def _clock() -> datetime:
    return datetime.now(timezone.utc)


def _input(candidate: Mapping) -> tuple[dict, str, list[str]]:
    subject = candidate.get("subject", {})
    statement = candidate.get("statement")
    refs = candidate.get("source_refs", [])
    if (not isinstance(subject, Mapping) or not subject or set(subject) - _SUBJECT_FIELDS
            or any(not isinstance(value, str) or not _REF.fullmatch(value)
                   for value in subject.values()) or not any(subject.values())):
        raise ValueError("subject must contain supported structured fields")
    if any(subject.get(field, "").lower() in _CONSENT_TOPICS for field in ("category", "topic")):
        raise ValueError("consent is a separate owner decision")
    if not isinstance(statement, str) or not statement.strip() or len(statement) > 4000:
        raise ValueError("statement must be 1 to 4000 characters")
    if (not isinstance(refs, list) or len(refs) > 100
            or any(not isinstance(ref, str) or not _REF.fullmatch(ref) for ref in refs)):
        raise ValueError("source_refs must contain structured references")
    return mask_pii(dict(subject)), mask_narrative(statement.strip()), sorted(set(mask_pii(refs)))


def _valid_to(fields: Mapping, now: datetime) -> str | None:
    until = fields.get("valid_to")
    if until is not None and (not isinstance(until, str) or expired_at(until, now)):
        raise ValueError("valid_to must be a future ISO date or timestamp")
    return until


def _persist_item(store: ZoneStore, merchant_id: str, payload: dict, expected: int | None = None) -> KnowledgeItem:
    return KnowledgeItem.from_dict(save(store, "item", merchant_id, payload["item_id"], payload, expected))


def submit_candidate(store: ZoneStore, merchant_id: str, candidate: Mapping | KnowledgeItem,
                     author: str) -> KnowledgeItem:
    """Treat all producer input as a pending hypothesis, never a confirmation."""
    if not isinstance(author, str) or not author.strip():
        raise ValueError("a producer is required")
    fields = candidate.to_dict() if isinstance(candidate, KnowledgeItem) else dict(candidate)
    if "subject" not in fields and fields.get("code"):
        fields["subject"] = {"code": fields["code"]}
    if "source_refs" not in fields and "refs" in fields:
        fields["source_refs"] = fields["refs"]
    subject, statement, refs = _input(fields)
    author = mask_pii(author.strip())
    now = _clock()
    until = _valid_to(fields, now)
    parts = ("candidate", merchant_id, subject, statement, refs, author)
    key = identity("KNW", *parts, until) if until else identity("KNW", *parts)
    existing = store.get(ZONE, "item", merchant_id, key)
    if existing:
        return KnowledgeItem.from_dict(existing)
    item = KnowledgeItem(key, merchant_id, "hypothesis", subject, statement, "record_backed", refs,
                         author, None, "pending", 0, now.isoformat(), until).to_dict()
    try:
        return _persist_item(store, merchant_id, {**item, "_effective_at": now.isoformat()}, 0)
    except VersionConflict:
        return KnowledgeItem.from_dict(store.get(ZONE, "item", merchant_id, key))


def _human(principal: Principal, merchant_id: str, subject: Mapping | None = None) -> str:
    if not isinstance(principal, Principal) or not principal.explicit:
        raise PermissionError("a named human principal is required")
    role = require(principal, merchant_id, "confirm_knowledge")
    if subject is not None:
        contextual = any(subject.get(field) in _OWNER_TOPICS for field in ("category", "topic"))
        if role != ("owner" if contextual else "accountant"):
            raise PermissionError("knowledge subject is outside this role's authority")
    return role


def _target(store: ZoneStore, principal: Principal, item_id: str,
            merchant_id: str | None) -> tuple[str, dict]:
    if not isinstance(principal, Principal):
        raise PermissionError("a named human principal is required")
    scope = (merchant_id,) if merchant_id is not None else tuple(principal.roles)
    for mid in scope:
        require(principal, mid, "read")
        if item := store.get(ZONE, "item", mid, item_id):
            _human(principal, mid, item["subject"])
            return mid, item
    raise KeyError("knowledge item not found")


def confirm(store: ZoneStore, principal: Principal, item_id: str, version: int, *,
            merchant_id: str | None = None, edits: Mapping | None = None) -> KnowledgeItem:
    mid, item = _target(store, principal, item_id, merchant_id)
    if item["version"] != version or item["status"] != "pending":
        raise VersionConflict("knowledge candidate is no longer pending at this version")
    return _confirm_item(store, principal, mid, item, version, edits, "ConfirmKnowledge")


def _confirm_item(store: ZoneStore, principal: Principal, mid: str, item: dict, version: int,
                  edits: Mapping | None, action: str) -> KnowledgeItem:
    if edits is not None and set(edits) - {"subject", "statement", "valid_to"}:
        raise ValueError("only the scope, statement and expiry may be edited")
    fields = {**item, **(edits or {})}
    subject, statement, refs = _input(fields)
    _human(principal, mid, subject)
    if not refs or statement == "[redacted]":
        raise ValueError("a source and a non-personal statement are required")
    if any(subject.get(name) != value for name, value in item["subject"].items()):
        raise ValueError("withdraw the original note before changing its scope")
    stamp = _clock()
    if expired_at(item.get("valid_to"), stamp):
        raise VersionConflict("knowledge item expired")
    until = _valid_to(fields, stamp)
    now = stamp.isoformat()
    with store.transaction(mid):
        result = _persist_item(store, mid, {**item, "tier": "verified", "subject": subject, "statement": statement,
                               "source_refs": refs, "confirmed_by": principal.account_id, "status": "active",
                               "evidence_basis": "human_confirmed", "valid_from": now, "valid_to": until,
                               "invalidated_by": None, "_agreement_versions": pin(store, mid, subject, refs),
                               "_effective_at": now, "_supersedes_content": action == "ReviseKnowledge"}, version)
        record_audit(store, mid, principal, action, result.item_id, {"version": result.version})
    return result


def reject(store: ZoneStore, principal: Principal, item_id: str, version: int, reason: str = "", *,
           merchant_id: str | None = None) -> KnowledgeItem:
    mid, item = _target(store, principal, item_id, merchant_id)
    if item["version"] != version or item["status"] != "pending":
        raise VersionConflict("knowledge candidate is no longer pending at this version")
    with store.transaction(mid):
        result = _persist_item(store, mid, {**item, "status": "rejected", "_effective_at": _clock().isoformat()}, version)
        record_audit(store, mid, principal, "RejectKnowledge", item_id,
                     {"version": result.version, "reason": mask_narrative(reason)})
    return result


def add_business_note(store: ZoneStore, principal: Principal, merchant_id: str, note: Mapping) -> KnowledgeItem:
    """A typed note is an attributed proposal. Only confirm() authorizes reuse."""
    subject, statement, refs = _input(note)
    _human(principal, merchant_id, subject)
    now = _clock()
    until = _valid_to(note, now)
    if statement == "[redacted]":
        raise ValueError("remove personal information from the note")
    key = identity("KNW", "note", merchant_id, principal.account_id, subject, statement, refs, until)
    existing = store.get(ZONE, "item", merchant_id, key)
    if existing:
        return KnowledgeItem.from_dict(existing)
    item = KnowledgeItem(key, merchant_id, "hypothesis", subject, statement, "record_backed",
                         refs or [f"note:{key}@1"], principal.account_id, None, "pending", 0,
                         now.isoformat(), until)
    with store.transaction(merchant_id):
        result = _persist_item(store, merchant_id, {**item.to_dict(), "_effective_at": now.isoformat()}, 0)
        record_audit(store, merchant_id, principal, "AddBusinessNote", key, {"version": result.version})
    return result


def withdraw(store: ZoneStore, principal: Principal, item_id: str, version: int, *,
             merchant_id: str | None = None) -> KnowledgeItem:
    mid, item = _target(store, principal, item_id, merchant_id)
    if item["version"] != version or item["status"] != "active" or item["tier"] != "verified":
        raise VersionConflict("verified knowledge is no longer active at this version")
    with store.transaction(mid):
        result = _persist_item(store, mid, {**item, "status": "expired", "invalidated_by": "withdrawn",
                                            "_effective_at": _clock().isoformat()}, version)
        record_audit(store, mid, principal, "WithdrawKnowledge", item_id, {"version": result.version})
    return result


def revise(store: ZoneStore, principal: Principal, item_id: str, version: int, edits: Mapping, *,
           merchant_id: str | None = None) -> KnowledgeItem:
    mid, item = _target(store, principal, item_id, merchant_id)
    if item["version"] != version or item["status"] != "active" or item["tier"] != "verified":
        raise VersionConflict("verified knowledge is no longer active at this version")
    return _confirm_item(store, principal, mid, item, version, edits, "ReviseKnowledge")


def item_history(store: ZoneStore, merchant_id: str, item_id: str) -> list[dict]:
    history = store.history(ZONE, "item", merchant_id, item_id)
    result = [public(entry["payload"]) for entry in history]
    for previous, successor in zip(result, history[1:]):
        if successor["payload"].get("_supersedes_content"):
            previous["status"] = "superseded"
    return result


def expire_on_policy_change(store: ZoneStore, merchant_id: str, policy_version: str, *,
                            changed_subjects: Collection[Mapping], as_of: AsOf | None = None,
                            build_key: str | None = None) -> int:
    """Expire active items only when a changed scope constrains their subject."""
    return _expire(store, merchant_id, as_of, policy_version, changed_subjects, build_key)


def expire_due(store: ZoneStore, merchant_id: str, as_of: AsOf) -> int:
    return _expire(store, merchant_id, as_of, "valid_to", ())


def _expire(store: ZoneStore, merchant_id: str, as_of: AsOf | None, reason: str,
            changed_subjects: Collection[Mapping], build_key: str | None = None) -> int:
    cutoff = instant(as_of or _clock())
    expired = 0
    for entry in store.list(ZONE, "item", merchant_id):
        item = entry["payload"]
        stamp = effective_at(item)
        if item.get("status") not in {"active", "pending"} or stamp is None or stamp > cutoff:
            continue
        if build_key and item.get("_build_key") == build_key:
            continue
        if reason == "valid_to":
            try:
                matched = expired_at(item.get("valid_to"), cutoff)
            except (TypeError, ValueError):
                continue
        else:
            subject = item.get("subject")
            if not isinstance(subject, dict):
                continue
            matched = any(
                (common := {field for field in scope if subject.get(field) is not None})
                and ("partner" not in scope or "partner" in common)
                and all(subject[field] == scope[field] for field in common)
                for scope in changed_subjects
            )
        if matched:
            _persist_item(store, merchant_id, {**item, "status": "expired", "invalidated_by": reason,
                                              "_effective_at": cutoff.isoformat()}, entry["version"])
            expired += 1
    return expired


def record_disposition(store: ZoneStore, principal: Principal, merchant_id: str, disposition: HumanDisposition,
                       knowledge_used: Collection[str]) -> list[str]:
    """Flag contradictions against the exact knowledge versions used on a case."""
    if _human(principal, merchant_id) != "accountant" or disposition.actor != principal.account_id:
        raise PermissionError("the assigned accountant must record the correction")
    return record_correction(store, merchant_id, disposition, knowledge_used)


def record_correction(store: ZoneStore, merchant_id: str, disposition: HumanDisposition | Mapping,
                      knowledge_used: Collection[str], *, rejected: bool = False) -> list[str]:
    """Consume the committed, already authorized disposition from C04.

    ``rejected``: the caller compared the review with the report and found the reading wrong, whatever the code.
    """
    if isinstance(disposition, Mapping):
        disposition = HumanDisposition.from_dict(disposition)
    if not rejected and (disposition.disposition != "corrected" or not disposition.corrected_code):
        return []
    flagged = []
    for reference in sorted(set(knowledge_used)):
        key, sep, version = reference.partition("@")
        if sep and not version.isdecimal():
            continue
        cutoff = instant(disposition.at)
        used = (store.get(ZONE, "item", merchant_id, key, int(version)) if sep
                else at_time(store, "item", merchant_id, key, cutoff))
        if (not used or used.get("status") != "active" or not (stamp := effective_at(used)) or stamp > cutoff
                or starts_after(used["valid_from"], cutoff) or expired_at(used.get("valid_to"), cutoff)):
            continue
        code = used["subject"].get("code")
        if not rejected and (not code or code == disposition.corrected_code):
            continue
        identity_key = identity("NEG", key, used["version"], disposition.case_key)
        save(store, "negative_transfer", merchant_id, identity_key,
             {"item_id": key, "item_version": used["version"], "case_key": disposition.case_key,
              "corrected_code": disposition.corrected_code, "_effective_at": disposition.at})
        flagged.append(key)
    return sorted(set(flagged))
