"""Offline labels and observed feedback metrics."""
from collections.abc import Collection, Iterable, Sequence

from backend.shared_state.zones import ZoneStore


def precision_at_k(ranked: Sequence[str], relevant: Collection[str], k: int) -> float:
    return len(set(ranked[:k]).intersection(relevant)) / k if k > 0 else 0.0


def coverage(results: Iterable[Collection[object]]) -> float:
    hits = [bool(result) for result in results]
    return sum(hits) / len(hits) if hits else 0.0


def count_negative_transfer(store: ZoneStore, merchant_id: str, item_id: str | None = None) -> int:
    feedback = store.list("Z11", "negative_transfer", merchant_id)
    if item_id is None:
        return len({entry["payload"]["case_key"] for entry in feedback})
    return sum(entry["payload"]["item_id"] == item_id for entry in feedback)
