"""S05 snapshot assembly, merge semantics and identities.

Identity split (feedback 3.5):
* ``artifact sha256``  – content of one file
* ``receipt_id``       – one reception event (kept in the intake log, NOT in digests)
* ``semantic_digest``  – normalised business content + coverage (what C02 reasons on)
* ``snapshot_digest``  – semantic digest + pinned provenance (artifacts, row locators)
Re-sending the same bytes under a new receipt changes neither digest, so no new
version and no ``DataSnapshotReady``. Same business data in different bytes gives
a provenance-only revision without a re-evaluation trigger.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace

from backend.common.canonical import digest

from .coverage import compute_coverage, intake_issue, record_day
from .models import (CollectionCoverage, IngestionMode, IntakeIssue,
                     NormalizedDataSnapshot, Record, Retryability, Severity, SourceArtifact, Window)
from .normalization import RowStats
from .profiles import CollectionSpec, SourceProfile
from .source_registry import SourceRegistry


# ---------------------------------------------------------------------------- merge semantics (S05, feedback 3.3)
@dataclass
class MergeResult:
    records: list[Record]
    issues: list[IntakeIssue] = field(default_factory=list)
    added: int = 0
    replaced: int = 0
    duplicate: int = 0
    rejected: int = 0
    removed: int = 0


def _in_window(rec: Record, spec: CollectionSpec, window: Window) -> bool:
    day = record_day(rec, spec)
    return day is not None and window.start <= day <= window.end


def merge_records(base: tuple[Record, ...], incoming: list[Record], mode: IngestionMode, spec: CollectionSpec,
                  export_window: Window | None = None, version_field: str | None = None) -> MergeResult:
    """Combine a committed collection with a new batch according to ``mode``.

    Deletions are never inferred from absence, except FULL_REPLACE inside the
    export window that the source attested.
    """
    if mode is IngestionMode.EVIDENCE_ONLY:
        raise ValueError("EVIDENCE_ONLY batches never modify transaction collections")
    if any(rec.collection != spec.name for rec in (*base, *incoming)):
        raise ValueError("record does not belong to the batch collection")
    by_key = {r.key: r for r in base}
    res = MergeResult(records=[])

    def issue(code: str, rec: Record, detail: str) -> None:
        res.issues.append(intake_issue(code, Severity.LIMITING, Retryability.FIX_SOURCE, detail,
                                       "Clarify the revision with the source.", spec.name, rec.merchant_id,
                                       rec.ref.locator))

    groups = defaultdict(list)
    for rec in incoming:
        groups[rec.key].append(rec)
    unique = []
    for key in sorted(groups):
        first, *repeats = groups[key]
        if any(rec.business_payload() != first.business_payload() for rec in repeats):
            res.rejected += len(groups[key])
            for rec in groups[key]:
                issue("IDENTITY_CONFLICT", rec, "incoming identity has conflicting payloads")
        else:
            unique.append((first, len(repeats)))

    if mode is IngestionMode.FULL_REPLACE:
        if not spec.time_field or export_window is None or export_window.start > export_window.end:
            raise ValueError("FULL_REPLACE requires an attested window and a collection time field")
        if res.rejected:
            raise ValueError("FULL_REPLACE cannot infer deletions from a conflicting batch")
        kept = {rec.key: rec for rec in base if not _in_window(rec, spec, export_window)}
        if any(rec.key in kept or not _in_window(rec, spec, export_window) for rec, _ in unique):
            raise ValueError("FULL_REPLACE cannot add or overwrite records outside its attested window")
        res.removed = len(base) - len(kept)
        res.records = [*kept.values(), *(rec for rec, _ in unique)]
        res.added = len(unique)
        res.duplicate = len(incoming) - res.added
        return res

    out = dict(by_key)
    for rec, repeats in unique:
        old = by_key.get(rec.key)
        res.duplicate += repeats
        if mode is IngestionMode.CORRECTION:
            if old is None:
                res.rejected += 1
                issue("CORRECTION_TARGET_NOT_FOUND", rec, "correction for an identity that was never received")
                continue
            if old.business_payload() == rec.business_payload():
                res.duplicate += 1
                continue
            out[rec.key] = replace(rec, revision=old.revision + 1)
            res.replaced += 1
            continue
        if old is None:
            out[rec.key] = rec
            res.added += 1
            continue
        if old.business_payload() == rec.business_payload():
            res.duplicate += 1
            continue
        if mode is IngestionMode.APPEND:
            res.rejected += 1
            issue("APPEND_IDENTITY_CONFLICT", rec, "append batch changes an existing identity")
            continue
        # UPSERT: accept only a strictly newer source version
        if version_field and rec.fields.get(version_field) is not None and old.fields.get(version_field) is not None \
                and rec.fields[version_field] > old.fields[version_field]:
            out[rec.key] = replace(rec, revision=old.revision + 1)
            res.replaced += 1
        else:
            res.rejected += 1
            issue("UPSERT_NOT_NEWER", rec, "changed payload without a newer source version")
    res.records = list(out.values())
    return res


# ---------------------------------------------------------------------------- digests (S05)
def _canon_records(recs) -> list:
    return sorted((r.business_payload() for r in recs), key=lambda d: d["key"])


def semantic_digest(snap: NormalizedDataSnapshot) -> str:
    return digest({
        "profile": f"{snap.profile_id}@{snap.profile_version}",
        "merchant": snap.merchant_id,
        "cutoff": snap.source_cutoff,
        "collections": {k: _canon_records(v) for k, v in sorted(snap.collections.items())},
        "reference": {k: _canon_records(v) for k, v in sorted(snap.reference_inputs.items())},
        "coverage": {k: {"status": c.status, "window": c.usable_window, "requested": c.declared_window,
                         "expected": c.expected, "attested": c.attested_complete, "reasons": c.reasons}
                     for k, c in sorted(snap.coverage.items())},
        "evidence": sorted(getattr(e, "evidence_id", str(e)) for e in snap.evidence_refs),
    })


def snapshot_digest(snap: NormalizedDataSnapshot) -> str:
    lineage = sorted((r.collection, r.key, r.ref.artifact_sha256, r.ref.locator)
                     for recs in list(snap.collections.values()) + list(snap.reference_inputs.values()) for r in recs)
    return digest({
        "semantic": snap.semantic_digest,
        "artifacts": sorted({(a.name, a.sha256) for a in snap.artifacts}),
        "lineage": lineage,
    })


def seal(snap: NormalizedDataSnapshot) -> NormalizedDataSnapshot:
    snap.semantic_digest = semantic_digest(snap)
    snap.snapshot_digest = snapshot_digest(snap)
    return snap


# ---------------------------------------------------------------------------- assembly (S05)
def assemble_snapshot(profile: SourceProfile, registry: SourceRegistry, merchant_id: str,
                      records: dict[str, list[Record]], stats: dict[tuple[str, str], RowStats],
                      received: set[str], blocked: dict[str, str], artifacts: dict[str, SourceArtifact],
                      issues: list[IntakeIssue], attested: bool,
                      export_windows: dict[str, Window] | None = None,
                      verified_collections: set[str] | None = None,
                      unscoped_quarantine: dict[str, int] | None = None) -> NormalizedDataSnapshot:
    """Build one merchant's snapshot. Never borrows another tenant's rows."""
    export_windows = export_windows or {}
    collections: dict[str, tuple[Record, ...]] = {}
    reference: dict[str, tuple[Record, ...]] = {}
    coverage: dict[str, CollectionCoverage] = {}
    used_artifacts: set[str] = set()
    if profile.manifest_file in artifacts:
        used_artifacts.add(profile.manifest_file)
    for spec in profile.collections:
        recs = records.get(spec.name, [])
        if spec.global_reference:
            mine = list(recs)
        else:
            mine = [r for r in recs if r.merchant_id == merchant_id]
        mine.sort(key=lambda r: r.key)
        if mine or spec.name in received:
            if spec.file in artifacts:
                used_artifacts.add(spec.file)
        if spec.role == "reference":
            reference[spec.name] = tuple(mine)
            continue
        collections[spec.name] = tuple(mine)
        coverage[spec.name] = compute_coverage(
            registry.entry(merchant_id, spec.name), spec, merchant_id, mine,
            stats.get((merchant_id, spec.name), RowStats()), spec.name in received, blocked.get(spec.name),
            export_windows.get(spec.name),
            attested and profile.full_export_attested and (verified_collections is None or spec.name in verified_collections),
            bool(unscoped_quarantine and unscoped_quarantine.get(spec.name)))
    my_issues = tuple(i for i in issues if i.merchant_id in (None, merchant_id))
    # unscoped issues are summarised without row locators of other tenants
    my_issues = tuple(i if i.merchant_id == merchant_id else replace(i, locator=None) for i in my_issues)
    snap = NormalizedDataSnapshot(
        merchant_id=merchant_id, profile_id=profile.profile_id, profile_version=profile.version,
        source_cutoff=profile.source_cutoff, timezone=profile.timezone, collections=collections,
        reference_inputs=reference, coverage=coverage, issues=my_issues,
        artifacts=tuple(sorted((artifacts[f] for f in used_artifacts), key=lambda a: a.name)),
    )
    return seal(snap)
