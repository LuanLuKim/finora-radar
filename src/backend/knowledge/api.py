"""In-process C14 interface for the orchestrator and merchant services."""
from backend.contracts import KnowledgeItem
from backend.shared_state.zones import ZoneStore

from .alerts import escalate
from .build import build_knowledge
from .cohort import case_subject
from .feedback import ai_record, lesson_scores, proven_ways, record_review
from .lifecycle import (add_business_note, confirm, record_correction, record_disposition, reject, revise,
                        submit_candidate, withdraw)
from .retrieval import current_knowledge, find_similar_cases, list_alerts, profile_at, search_knowledge
from .storage import AsOf, identity, instant, save


def profile(store: ZoneStore, merchant_id: str, as_of: AsOf | None = None) -> dict | None:
    return profile_at(store, merchant_id, as_of)


def record_case_outcome(store: ZoneStore, mid: str, key: str, fields: dict) -> None:
    if fields.get('simulated') is not False or not fields.get("evidence_refs"):
        return
    if fields.get("merchant_id", mid) != mid or fields.get("case_key", key) != key:
        raise ValueError("outcome outside case scope")
    stamp = instant(fields['as_of']).isoformat()
    item_id = identity('KNW', 'outcome', mid, key, fields['release_id'])
    item = KnowledgeItem(item_id, mid, 'observed', {'topic': 'case_outcome', 'case_key': key},
                         f"Verified case outcome: {fields['attribution']}.", 'record_backed',
                         fields['evidence_refs'], 'resolution', None, 'active', 0, stamp)
    payload = item.to_dict()
    del payload["version"]  # save owns the version and deduplicates event replay.
    save(store, 'item', mid, item_id, {**payload, "_effective_at": stamp})


__all__ = ["add_business_note", "ai_record", "build_knowledge", "case_subject", "confirm", "current_knowledge", "escalate", "find_similar_cases",
           "lesson_scores", "list_alerts", "profile", "proven_ways", "record_case_outcome", "record_correction", "record_disposition", "record_review", "reject",
           "revise", "search_knowledge", "submit_candidate", "withdraw"]
