"""Merchant-local cache of schema-checked model results."""
from __future__ import annotations

import hashlib
import json

from backend.shared_state.errors import VersionConflict
from backend.shared_state.zones import ZoneStore


def cache_key(agent: str, case_version: str, knowledge_snapshot_version: str, policy_version: str,
              prompt_version: str, model: str) -> str:
    dimensions = [agent, case_version, knowledge_snapshot_version, policy_version, prompt_version, model]
    return hashlib.sha256(json.dumps(dimensions, separators=(',', ':')).encode()).hexdigest()


class AgentCache:
    def __init__(self, store: ZoneStore) -> None:
        self._store = store

    def get(self, merchant_id: str, key: str) -> dict | None:
        return self._store.get('AI', 'ai_cache', merchant_id, key)

    def put(self, merchant_id: str, key: str, payload: dict) -> None:
        try:
            self._store.put('AI', 'ai_cache', merchant_id, key, payload, 'agents', 0)
        except VersionConflict:
            return
