"""Source coverage and structured intake diagnostics."""
from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from .models import CollectionCoverage, CoverageStatus, IntakeIssue, Record, Retryability, Severity, Window
from .profiles import CollectionSpec
from .source_registry import RegistryEntry

if TYPE_CHECKING:
    from .normalization import RowStats


def intake_issue(code: str, sev: Severity, retry: Retryability, detail: str, remediation: str,
                 collection: str | None = None, merchant: str | None = None, locator: str | None = None) -> IntakeIssue:
    return IntakeIssue(code, sev, retry, collection, merchant, locator, detail, remediation)


def record_day(rec: Record, spec: CollectionSpec) -> date | None:
    if not spec.time_field:
        return None
    v = rec.fields.get(spec.time_field)
    if isinstance(v, datetime):   # datetime is a date subclass: check it first
        return v.date()
    return v


def compute_coverage(entry: RegistryEntry | None, spec: CollectionSpec, merchant_id: str, records: list[Record],
                     stats: RowStats, received: bool, blocked_reason: str | None,
                     export_window: Window | None, attested: bool,
                     unscoped_quarantine: bool = False) -> CollectionCoverage:
    stats.validate()
    expected = bool(entry and entry.expected)
    basis = entry.basis if entry else "collection not registered for merchant"
    requested = entry.requested_window if entry else None
    days = [d for d in (record_day(r, spec) for r in records) if d is not None]
    cov = CollectionCoverage(
        merchant_id=merchant_id, collection=spec.name, status=CoverageStatus.UNKNOWN, expected=expected,
        expectation_basis=basis, attested_complete=bool(expected and received and not blocked_reason and attested),
        declared_window=requested, usable_window=None,
        observed_min=min(days) if days else None, observed_max=max(days) if days else None,
        rows_seen=stats.seen, rows_accepted=stats.accepted, rows_duplicate=stats.duplicate,
        rows_quarantined=stats.quarantined, rows_out_of_scope=stats.out_of_scope,
    )
    reasons: list[str] = []
    if blocked_reason:
        cov.status = CoverageStatus.MISSING if expected else CoverageStatus.UNKNOWN
        reasons.append(f"RECEIVED_BUT_UNUSABLE:{blocked_reason}")
    elif not received:
        cov.status = CoverageStatus.MISSING if expected else CoverageStatus.NOT_APPLICABLE
        reasons.append("NOT_RECEIVED" if expected else "NOT_EXPECTED")
    elif entry and entry.not_applicable_when_unexpected and not stats.quarantined and not unscoped_quarantine:
        cov.status = CoverageStatus.NOT_APPLICABLE
        reasons.append("NOT_EXPECTED" if records else "NOT_EXPECTED_NO_ROWS")
    else:
        window = requested
        if export_window is not None and requested is not None:
            lo, hi = max(export_window.start, requested.start), min(export_window.end, requested.end)
            window = Window(lo, hi) if lo <= hi else None
            if window is None or not export_window.covers(requested.start, requested.end):
                reasons.append("WINDOW_GAP")
        if stats.quarantined or unscoped_quarantine:
            cov.status = CoverageStatus.PARTIAL
            if stats.quarantined:
                reasons.append("ROWS_QUARANTINED")
            if unscoped_quarantine:
                reasons.append("UNSCOPED_ROWS_QUARANTINED")
        elif not records:
            if not expected:
                cov.status = CoverageStatus.NOT_APPLICABLE
                reasons.append("NOT_EXPECTED_NO_ROWS")
            elif cov.attested_complete and entry and entry.empty_means_none:
                cov.status = CoverageStatus.COMPLETE if "WINDOW_GAP" not in reasons else CoverageStatus.PARTIAL
                reasons.append("ATTESTED_EMPTY")
            else:
                cov.status = CoverageStatus.UNKNOWN
                reasons.append("EMPTY_NOT_ATTESTED")
        elif "WINDOW_GAP" in reasons:
            cov.status = CoverageStatus.PARTIAL
        elif cov.attested_complete or (not expected and attested):
            cov.status = CoverageStatus.COMPLETE
        else:
            cov.status = CoverageStatus.UNKNOWN
            reasons.append("COMPLETENESS_NOT_ATTESTED")
        cov.usable_window = window if cov.status in (CoverageStatus.COMPLETE, CoverageStatus.PARTIAL) else None
    cov.reasons = tuple(reasons)
    return cov
