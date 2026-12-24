"""C01 domain model (see docs/components/c01-data-integration.md).

Everything here is *observational*: records carry what a source asserted, plus
lineage. No match status, no financial truth.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any


class CoverageStatus(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    MISSING = "missing"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class IngestionMode(str, Enum):
    """Merge semantics a source profile declares per collection (L3 §5)."""

    FULL_REPLACE = "full_replace"    # batch replaces the collection inside its attested export scope
    APPEND = "append"                # new identities only; same identity+payload = duplicate; changed payload = conflict
    UPSERT = "upsert"                # changed payload under same identity = new revision if source version is newer
    CORRECTION = "correction"        # replaces existing identities only; unknown identity = issue
    EVIDENCE_ONLY = "evidence_only"  # adds evidence refs, never touches transaction collections


class Severity(str, Enum):
    BLOCKING = "blocking"   # artifact/collection not usable
    LIMITING = "limiting"   # usable with a known gap (coverage reflects it)
    WARNING = "warning"     # usable, informational


class Retryability(str, Enum):
    TRANSIENT = "transient"          # same request may succeed on retry
    FIX_SOURCE = "fix_source"        # source/export must be corrected and re-sent
    USER_ACTION = "user_action"      # merchant must provide/confirm something
    NONE = "none"                    # nothing to retry (informational)


@dataclass(frozen=True)
class SourceRef:
    """Exact pointer back to the source row (compatible with C02 §5 SourceRef)."""

    system: str
    collection: str
    key: str
    merchant_id: str | None
    artifact_sha256: str
    locator: str            # e.g. "row:17" (CSV record number, header excluded)
    mapping_version: str

    def short(self) -> str:
        return f"{self.collection}:{self.key}"


@dataclass(frozen=True)
class Record:
    collection: str
    key: str
    merchant_id: str | None
    fields: dict[str, Any]
    ref: SourceRef
    transforms: tuple[str, ...] = ()       # rule ids applied (e.g. "TRIM:channel_order_ref")
    tokens: tuple[str, ...] = ()           # explicit reference tokens extracted from free text
    revision: int = 1

    def get(self, name: str, default: Any = None) -> Any:
        return self.fields.get(name, default)

    def payload_digest_input(self) -> dict[str, Any]:
        return {"key": self.key, "fields": self.fields, "tokens": list(self.tokens), "rev": self.revision}

    def business_payload(self) -> dict[str, Any]:
        raw_fields = {f"{transform.removeprefix('TRIM:')}__raw" for transform in self.transforms
                      if transform.startswith("TRIM:")}
        fields = {name: value for name, value in self.fields.items() if name not in raw_fields}
        return {"key": self.key, "fields": fields, "tokens": self.tokens}


@dataclass(frozen=True)
class IntakeIssue:
    """Structured diagnostic (feedback 3.6). Carries no raw PII values."""

    code: str
    severity: Severity
    retryability: Retryability
    collection: str | None
    merchant_id: str | None
    locator: str | None
    detail: str
    remediation: str


@dataclass(frozen=True)
class Window:
    start: date
    end: date

    def covers(self, start: date, end: date) -> bool:
        return self.start <= start and end <= self.end


@dataclass
class CollectionCoverage:
    merchant_id: str
    collection: str
    status: CoverageStatus
    expected: bool
    expectation_basis: str
    attested_complete: bool
    declared_window: Window | None
    usable_window: Window | None
    observed_min: date | None = None
    observed_max: date | None = None
    rows_seen: int = 0
    rows_accepted: int = 0
    rows_duplicate: int = 0
    rows_quarantined: int = 0
    rows_out_of_scope: int = 0
    rows_expected: int | None = None
    reasons: tuple[str, ...] = ()

    def usable(self) -> bool:
        return self.status in (CoverageStatus.COMPLETE, CoverageStatus.PARTIAL, CoverageStatus.NOT_APPLICABLE)


@dataclass(frozen=True)
class SourceArtifact:
    name: str                 # logical path inside the package, e.g. data/payments.csv
    sha256: str               # artifact_digest (feedback 3.5)
    md5: str                  # only to compare with the BTC manifest; not an auth mechanism
    size: int
    receipt_id: str           # identity of *this* reception (feedback 3.5)
    received_at: datetime


@dataclass(frozen=True)
class SnapshotRef:
    merchant_id: str
    snapshot_version: int
    snapshot_digest: str
    semantic_digest: str


@dataclass
class NormalizedDataSnapshot:
    merchant_id: str
    profile_id: str
    profile_version: str
    source_cutoff: date
    timezone: str
    collections: dict[str, tuple[Record, ...]]
    reference_inputs: dict[str, tuple[Record, ...]]
    coverage: dict[str, CollectionCoverage]
    issues: tuple[IntakeIssue, ...]
    artifacts: tuple[SourceArtifact, ...]
    evidence_refs: tuple[Any, ...] = ()
    semantic_digest: str = ""
    snapshot_digest: str = ""
    snapshot_version: int = 0
    base_version: int | None = None

    @property
    def ref(self) -> SnapshotRef:
        return SnapshotRef(self.merchant_id, self.snapshot_version, self.snapshot_digest, self.semantic_digest)

    def records(self, collection: str) -> tuple[Record, ...]:
        return self.collections.get(collection, ())


@dataclass(frozen=True)
class EventIntent:
    """Event intent; becomes an event only after the C09 commit (C01 §6.1)."""

    event: str
    merchant_id: str
    subject_refs: tuple[str, ...]
    attributes: dict[str, Any] = field(default_factory=dict)
