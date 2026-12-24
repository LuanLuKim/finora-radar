"""S05 Uncertainty register -> VerificationTask (C02 §4 S05).

Tasks have a stable ``task_key`` (kind + target) and a ``task_version`` that
changes only when material content changes, so C03/C07 can tell new work from
re-sent work.
"""
from __future__ import annotations

from backend.common.canonical import digest

from .diagnosis import Diagnosis
from .matching import MatchIndex
from .model import VerificationTask


def build_tasks(merchant_id: str, ix: MatchIndex, diag: Diagnosis, capabilities: dict) -> list[VerificationTask]:
    items: dict[str, VerificationTask] = {}

    def put(kind: str, target: str, discriminator: str, candidates=(), gaps=()) -> None:
        key = "VT-" + digest([merchant_id, kind, target])[:16]
        version = digest([discriminator, sorted(candidates), sorted(gaps)])[:12]
        if key in items:     # same uncertainty raised twice: merge evidence, keep one task
            old = items[key]
            candidates = tuple(sorted(set(old.candidates) | set(candidates)))
            gaps = tuple(sorted(set(old.gaps) | set(gaps)))
            version = digest([discriminator, list(candidates), list(gaps)])[:12]
        items[key] = VerificationTask(key, version, merchant_id, kind, target, discriminator,
                                      tuple(sorted(candidates)), tuple(sorted(gaps)))

    for a in ix.ambiguities:
        put(a.kind, a.target, a.discriminator, a.candidates)
    for u in diag.uncertainties:
        put(u.kind, u.target, u.discriminator, u.candidates, u.gaps)
    for name, cap in sorted(capabilities.items()):
        if not cap.available:
            put("coverage_gap", f"capability:{name}", "capability unavailable for this snapshot", (), cap.reasons)
    return sorted(items.values(), key=lambda t: t.task_key)
