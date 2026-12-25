"""C01 public interface (C01 §7): ``prepare_snapshot`` per merchant from a package,
plus incremental batches with declared ingestion modes.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path

from .coverage import compute_coverage
from .intake import PackageIntake, load_package
from .models import CoverageStatus, IngestionMode, IntakeIssue, NormalizedDataSnapshot, Record, Window
from .normalization import NormalizedBatch, RowStats, normalize_package
from .profiles import BTC_PROFILE, SourceProfile
from .source_registry import SourceRegistry, build_btc_registry
from .snapshot import assemble_snapshot, merge_records, seal


@dataclass
class PackageResult:
    profile: SourceProfile
    intake: PackageIntake
    batch: NormalizedBatch
    registry: SourceRegistry
    snapshots: dict[str, NormalizedDataSnapshot]
    issues: list[IntakeIssue] = field(default_factory=list)


def declared_until(profile: SourceProfile, manifest: dict | None) -> SourceProfile:
    """The export says how far it reaches (manifest ``as_of``). The profile's own dates are only the default."""
    stated = (manifest or {}).get('as_of')
    try:
        end = date.fromisoformat(stated[:10]) if isinstance(stated, str) else None
    except ValueError:
        end = None
    if end is None or end < profile.declared_window.start:
        return profile
    return replace(profile, declared_window=Window(profile.declared_window.start, end), source_cutoff=end)


def ingest_package(root: Path | str, receipt_id: str, received_at: datetime, profile: SourceProfile = BTC_PROFILE,
                   only: set[str] | None = None, export_windows: dict[str, Window] | None = None,
                   merchants: set[str] | None = None) -> PackageResult:
    """Read, verify, normalise and split a multi-merchant package into per-merchant snapshots."""
    intake = load_package(root, profile, receipt_id, received_at, only=only)
    profile = declared_until(profile, intake.manifest)
    batch = normalize_package(intake.tables, profile)
    issues = list(intake.issues) + list(batch.issues)
    merchants_recs = batch.records.get("merchants", [])
    registry = build_btc_registry(profile, merchants_recs, batch.records.get("merchant_provider_contracts", []),
                                  batch.records.get("payments", []), manifest_present=intake.manifest is not None,
                                  verified_collections=intake.verified_collections)
    known = set(registry.merchants)
    # rows of merchants that are not onboarded are out of scope (never published)
    for (mid, coll), st in batch.stats.items():
        if mid not in known:
            batch.stats[(mid, coll)] = RowStats(seen=st.seen, out_of_scope=st.seen)
        batch.stats[(mid, coll)].validate()
    for collection, records in batch.records.items():
        batch.records[collection] = [r for r in records if r.merchant_id is None or r.merchant_id in known]
    received = set(intake.tables) | set(intake.blocked)
    snaps = {}
    for mid in registry.merchants:
        if merchants is not None and mid not in merchants:
            continue
        snaps[mid] = assemble_snapshot(profile, registry, mid, batch.records, batch.stats, received, intake.blocked,
                                       intake.artifacts, issues, attested=intake.manifest is not None,
                                       export_windows=export_windows,
                                       verified_collections=intake.verified_collections,
                                       unscoped_quarantine=batch.unscoped_quarantine)
    return PackageResult(profile, intake, batch, registry, snaps, issues)


def apply_batch(base: NormalizedDataSnapshot, collection: str, incoming: list[Record], mode: IngestionMode,
                registry: SourceRegistry, profile: SourceProfile = BTC_PROFILE,
                export_window: Window | None = None, version_field: str | None = None,
                extra_artifacts=()) -> tuple[NormalizedDataSnapshot, list[IntakeIssue]]:
    """Produce a new candidate from a committed snapshot plus one incremental batch.

    The base snapshot object is never mutated (historical revisions stay intact).
    """
    spec = profile.spec(collection)
    scope = None if spec.global_reference else base.merchant_id
    if any(r.merchant_id != scope or r.ref.merchant_id != scope
           or (spec.merchant_field and r.get(spec.merchant_field) != scope) for r in incoming):
        raise ValueError("incoming batch contains records of another merchant scope")
    res = merge_records(base.collections.get(collection, ()), incoming, mode, spec, export_window, version_field)
    new_colls = dict(base.collections)
    new_colls[collection] = tuple(sorted(res.records, key=lambda r: r.key))
    old_cov = base.coverage[collection]
    full_replace = mode is IngestionMode.FULL_REPLACE
    stats = RowStats(seen=len(incoming), accepted=res.added + res.replaced,
                     duplicate=res.duplicate, quarantined=res.rejected)
    cov = compute_coverage(registry.entry(base.merchant_id, collection), spec, base.merchant_id, res.records, stats,
                           True, None, export_window if full_replace else old_cov.usable_window,
                           attested=full_replace or old_cov.attested_complete)
    if not full_replace and old_cov.status is CoverageStatus.PARTIAL:
        cov.status = CoverageStatus.PARTIAL
        cov.usable_window = old_cov.usable_window
        prior_gaps = tuple(reason for reason in old_cov.reasons if reason != "ATTESTED_EMPTY")
        cov.reasons = tuple(dict.fromkeys((*prior_gaps, *cov.reasons)))
    new_cov = dict(base.coverage)
    new_cov[collection] = cov
    artifacts = {(a.name, a.sha256): a for a in base.artifacts}
    for artifact in extra_artifacts:
        artifacts.setdefault((artifact.name, artifact.sha256), artifact)
    snap = replace(base, collections=new_colls, coverage=new_cov,
                   issues=tuple(base.issues) + tuple(res.issues),
                   artifacts=tuple(artifacts[key] for key in sorted(artifacts)),
                   semantic_digest="", snapshot_digest="", snapshot_version=0, base_version=base.snapshot_version)
    return seal(snap), res.issues
