"""Business knowledge routes with merchant-scoped access controls."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from backend.governance.authz import require
from backend.governance.identity import Principal
from backend.knowledge import api as knowledge
from backend.knowledge.retrieval import list_items
from backend.knowledge.settings import parameter
from backend.knowledge.storage import instant
from backend.shared_state.zones import ZoneStore
from backend.presentation.accountant import alert_view
from backend.presentation.plain import knowledge_view

from . import HttpError, Route

if TYPE_CHECKING:
    from ..server import FinoraApi


def _cutoff(query: dict[str, list[str]]) -> datetime:
    raw = query.get("as_of", [None])[0]
    try:
        return instant(raw) if raw else datetime.now(timezone.utc)
    except ValueError as exc:
        raise HttpError(400, "as_of must be an ISO date or offset-aware timestamp") from exc


def _role(principal: Principal | None, mid: str, permission: str = "read") -> str:
    if principal is None:
        raise PermissionError("a named principal is required")
    return require(principal, mid, permission)


def routes(api: FinoraApi) -> list[Route]:
    prefix = r"/api/merchants/([^/]+)"
    store = ZoneStore(api.db)

    def causes(mid):
        """Tên tiếng Việt của nguyên nhân; bộ route chạy không kèm engine thì bỏ trống."""
        binding = getattr(api, 'binding', None)
        return binding(mid)[0].policy.root_causes if binding else {}

    def items(match, query, body, principal) -> dict:
        mid = match[0]
        role = _role(principal, mid)
        status, tier = (query.get(key, [None])[0] for key in ("status", "tier"))
        if status not in {None, "active", "pending", "rejected", "superseded", "expired"}:
            raise HttpError(400, "invalid knowledge status filter")
        if tier not in {None, "policy", "observed", "verified", "hypothesis"}:
            raise HttpError(400, "invalid knowledge tier filter")
        names = causes(mid)
        degraded = []
        rows = list_items(store, mid, _cutoff(query), status=status, tier=tier, degraded=degraded)
        return {"items": [knowledge_view(item, names) for item in rows
                          if role in {"owner", "accountant"} or item["usable_as_context"]],
                "degraded": degraded, "ai_record": knowledge.ai_record(store, mid)}

    def decision(match, query, body, principal) -> dict:
        mid, item_id, command = match
        _role(principal, mid, "confirm_knowledge")
        version = body.get("version")
        if type(version) is not int or version < 1:
            raise HttpError(400, "version must be a positive integer")
        try:
            if command in {"confirm", "revise"}:
                edits = body.get("edits")
                if edits is not None and not isinstance(edits, dict):
                    raise ValueError("edits must be an object")
                if command == "revise" and not edits:
                    raise ValueError("revision requires edits")
                fn = knowledge.confirm if command == "confirm" else knowledge.revise
                item = fn(store, principal, item_id, version, merchant_id=mid, edits=edits)
            elif command == "withdraw":
                item = knowledge.withdraw(store, principal, item_id, version, merchant_id=mid)
            else:
                reason = body.get("reason", "")
                if not isinstance(reason, str):
                    raise ValueError("reason must be a string")
                item = knowledge.reject(store, principal, item_id, version, reason, merchant_id=mid)
        except KeyError as exc:
            raise HttpError(404, "knowledge item not found") from exc
        except ValueError as exc:
            raise HttpError(400, str(exc)) from exc
        return {"item": item.to_dict()}

    def notes(match, query, body, principal) -> dict:
        mid = match[0]
        _role(principal, mid, "confirm_knowledge")
        try:
            if set(body) - {"case_key", "subject", "statement", "source_refs", "valid_to"}:
                raise ValueError("unsupported note fields")
            if "case_key" in body:
                key = body["case_key"]
                if not isinstance(key, str) or not key or "subject" in body or "source_refs" in body:
                    raise ValueError("case notes inherit their scope and source")
                ctx, release = api.binding(mid)
                subject = knowledge.case_subject(ctx, release, key)
                if release.merchant_id != mid or not subject:
                    raise HttpError(404, "case not found")
                body = {**body, "subject": subject, "source_refs": [f"case:{key}@{release.release_id}"]}
            elif body.get("source_refs"):
                raise ValueError("provide case_key to link a case source")
            item = knowledge.add_business_note(store, principal, mid, body)
        except ValueError as exc:
            raise HttpError(400, str(exc)) from exc
        return {"item": item.to_dict()}

    def alerts(match, query, body, principal) -> dict:
        mid = match[0]
        role = _role(principal, mid)
        rows = knowledge.list_alerts(store, mid, _cutoff(query))
        return {"alerts": [row.to_dict() for row in rows if role == "accountant" or (role == "owner" and (
            row.escalated_to_owner_by or (row.type == "major_incident" and row.metric.get("customer_money"))))]}

    def escalation(match, query, body, principal) -> dict:
        mid, alert_id = match
        if _role(principal, mid) != "accountant":
            raise PermissionError("only an accountant can escalate an alert to the owner")
        try:
            return {"alert": alert_view(knowledge.escalate(store, principal, alert_id, merchant_id=mid),
                                        causes(mid))}
        except KeyError as exc:
            raise HttpError(404, "active alert not found") from exc

    def similar(match, query, body, principal) -> dict:
        mid, case_key = match
        _role(principal, mid)
        try:
            k = int(query["k"][0]) if "k" in query else int(parameter("similar_case_k")["value"])
            if not 1 <= k <= 50:
                raise ValueError
        except ValueError as exc:
            raise HttpError(400, "k must be an integer between 1 and 50") from exc
        rows = knowledge.find_similar_cases(store, mid, case_key, _cutoff(query), k)
        return {"similar_cases": [row.to_dict() for row in rows]}

    def profile(match, query, body, principal) -> dict:
        mid = match[0]
        _role(principal, mid)
        return {"profile": knowledge.profile(store, mid, _cutoff(query))}

    return [
        ("GET", rf"{prefix}/knowledge", items),
        ("POST", rf"{prefix}/knowledge/([^/]+)/(confirm|reject|revise|withdraw)", decision),
        ("POST", rf"{prefix}/knowledge/notes", notes),
        ("GET", rf"{prefix}/alerts", alerts),
        ("POST", rf"{prefix}/alerts/([^/]+)/escalate", escalation),
        ("GET", rf"{prefix}/cases/([^/]+)/similar", similar),
        ("GET", rf"{prefix}/business-profile", profile),
    ]
