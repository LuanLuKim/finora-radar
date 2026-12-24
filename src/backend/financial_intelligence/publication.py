"""JSON persistence envelope for a published or nonactivating C02 release."""
from __future__ import annotations

import json

from backend.common.canonical import canonical_json
from .model import FinancialStateRelease

def release_body(rel: FinancialStateRelease) -> dict:
    return {"merchant_id": rel.merchant_id, "run_mode": rel.run_mode.value, "may_activate": rel.may_activate,
            "as_of": rel.as_of, "snapshot_digest": rel.input_versions.get("snapshot_digest", ""),
            "payload": json.loads(canonical_json(rel))}
