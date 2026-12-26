"""A cursor is a proposal until its batch and deferred rows are committed together."""
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol


@dataclass(frozen=True)
class Batch:
    tables: dict[str, list[dict]]
    next_cursor: dict
    complete_through: date | None
    versions: dict[str, int]


class Channel(Protocol):
    merchant_id: str
    channel_id: str
    sources: tuple[str, ...]
    simulated: bool
    late_days: int

    def fetch(self, cursor: dict, until: datetime, *, observed_at: datetime | None = None) -> Batch: ...


from .bank import Bank  # noqa: E402
from .marketplace import Marketplace  # noqa: E402

__all__ = ['Batch', 'Channel', 'Bank', 'Marketplace']
