"""S01 intake + S02 adapter: capture artifacts byte-for-byte, verify the manifest,
parse CSV records per profile. No business semantics here.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .coverage import intake_issue
from .models import IntakeIssue, Retryability, Severity, SourceArtifact
from .profiles import CollectionSpec, SourceProfile


@dataclass(frozen=True)
class RawTable:
    spec: CollectionSpec
    artifact: SourceArtifact
    header: tuple[str, ...]
    rows: tuple[dict[str, str], ...]   # column -> raw string, per CSV *record* (not text line)


@dataclass
class PackageIntake:
    profile: SourceProfile
    artifacts: dict[str, SourceArtifact]
    tables: dict[str, RawTable]                 # collection -> parsed table (only if readable + integrity ok)
    issues: list[IntakeIssue]
    blocked: dict[str, str]                     # collection -> reason code (received but unusable)
    not_received: set[str]
    manifest: dict | None
    verified_collections: set[str] = field(default_factory=set)


def capture_artifact(name: str, data: bytes, receipt_id: str, received_at: datetime) -> SourceArtifact:
    if received_at.utcoffset() is None:
        raise ValueError("received_at must be offset-aware")
    return SourceArtifact(
        name=name,
        sha256=hashlib.sha256(data).hexdigest(),
        md5=hashlib.md5(data).hexdigest(),  # noqa: S324 - manifest comparison only
        size=len(data),
        receipt_id=receipt_id,
        received_at=received_at,
    )


def parse_csv(data: bytes, spec: CollectionSpec, artifact: SourceArtifact, encoding: str
              ) -> tuple[RawTable | None, list[IntakeIssue]]:
    issues: list[IntakeIssue] = []
    try:
        text = data.decode(encoding)          # utf-8-sig strips a leading BOM if present
    except UnicodeDecodeError as exc:
        issues.append(intake_issue("UNREADABLE_ENCODING", Severity.BLOCKING, Retryability.FIX_SOURCE,
                             f"cannot decode as {encoding} at byte {exc.start}",
                             "Re-export the file as UTF-8.", spec.name))
        return None, issues
    if text.startswith("﻿"):
        # a second BOM (or BOM with a non-sig codec) would corrupt the first column name
        issues.append(intake_issue("UNEXPECTED_BOM", Severity.BLOCKING, Retryability.FIX_SOURCE,
                             "file starts with a byte-order mark after decoding", "Re-export without duplicate BOM.",
                             spec.name))
        return None, issues
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = tuple(next(reader))
    except StopIteration:
        issues.append(intake_issue("EMPTY_FILE", Severity.BLOCKING, Retryability.FIX_SOURCE, "file has no header",
                             "Re-export including the header row.", spec.name))
        return None, issues
    except csv.Error:
        return None, [_unreadable_csv(spec)]
    missing = [f.name for f in spec.fields if f.name not in header and not f.optional]
    if missing:
        issues.append(intake_issue("SCHEMA_MISSING_COLUMN", Severity.BLOCKING, Retryability.FIX_SOURCE,
                             f"missing columns: {', '.join(missing)}",
                             "Export with the documented layout or register a new profile version.", spec.name))
        return None, issues
    if len(header) != len(set(header)):
        return None, [intake_issue("SCHEMA_DUPLICATE_COLUMN", Severity.BLOCKING, Retryability.FIX_SOURCE,
                                   "header contains duplicate column names", "Re-export with unique columns.",
                                   spec.name)]
    # Accept declared optional extensions even when absent from the default export header.
    accepted = {f.name for f in spec.fields}
    unknown = [c for c in header if c not in accepted]
    if unknown:
        issues.append(intake_issue("SCHEMA_UNKNOWN_COLUMN", Severity.WARNING, Retryability.NONE,
                             f"{len(unknown)} columns have no mapped semantics",
                             "Review the profile if these columns matter.", spec.name))
    rows = []
    mapped = [(index, name) for index, name in enumerate(header) if name in accepted]
    try:
        for number, values in enumerate(reader, start=1):
            locator = f"row:{number}"
            if len(values) != len(header):
                issues.append(intake_issue("ROW_WIDTH_MISMATCH", Severity.LIMITING, Retryability.FIX_SOURCE,
                                     f"record has {len(values)} cells, header has {len(header)}",
                                     "Fix quoting in the export.", spec.name, locator=locator))
                rows.append({"__malformed__": "1", "__locator__": locator})
                continue
            row = {name: values[index] for index, name in mapped}
            row["__locator__"] = locator
            rows.append(row)
    except csv.Error:
        return None, [*issues, _unreadable_csv(spec)]
    return RawTable(spec, artifact, header, tuple(rows)), issues

def _unreadable_csv(spec: CollectionSpec) -> IntakeIssue:
    return intake_issue("UNREADABLE_CSV", Severity.BLOCKING, Retryability.FIX_SOURCE,
                        "CSV parser rejected the file", "Re-export using the documented CSV layout.", spec.name)


def load_package(root: Path | str, profile: SourceProfile, receipt_id: str, received_at: datetime,
                 only: set[str] | None = None) -> PackageIntake:
    """Read a multi-merchant package (sandbox operator permission, C01 A01.3)."""
    root = Path(root)
    artifacts: dict[str, SourceArtifact] = {}
    tables: dict[str, RawTable] = {}
    issues: list[IntakeIssue] = []
    blocked: dict[str, str] = {}
    not_received: set[str] = set()
    verified_collections: set[str] = set()

    manifest = None
    if profile.manifest_file:
        mpath = root / profile.manifest_file
        if mpath.exists():
            mbytes = mpath.read_bytes()
            artifacts[profile.manifest_file] = capture_artifact(profile.manifest_file, mbytes, receipt_id, received_at)
            try:
                parsed = json.loads(mbytes.decode("utf-8-sig"))
                if not isinstance(parsed, dict) or not isinstance(parsed.get("files"), dict):
                    raise ValueError("manifest has no file map")
                manifest = parsed
            except ValueError:
                issues.append(intake_issue("MANIFEST_UNREADABLE", Severity.LIMITING, Retryability.FIX_SOURCE,
                                     "manifest cannot be parsed; completeness cannot be attested",
                                     "Provide a valid manifest."))
        else:
            issues.append(intake_issue("MANIFEST_MISSING", Severity.LIMITING, Retryability.USER_ACTION,
                                 "no manifest; collections are not attested complete",
                                 "Provide the export manifest or confirm completeness per source."))

    declared = (manifest or {}).get("files", {})
    for spec in profile.collections:
        if only is not None and spec.name not in only:
            not_received.add(spec.name)
            continue
        path = root / spec.file
        if not path.exists():
            not_received.add(spec.name)
            issues.append(intake_issue("SOURCE_NOT_RECEIVED", Severity.LIMITING, Retryability.USER_ACTION,
                                 f"{spec.file} not present in the package", "Upload the missing export.", spec.name))
            continue
        data = path.read_bytes()
        art = capture_artifact(spec.file, data, receipt_id, received_at)
        artifacts[spec.file] = art
        table, parse_issues = parse_csv(data, spec, art, profile.encoding)
        issues.extend(parse_issues)
        if table is None:
            blocked[spec.name] = parse_issues[-1].code if parse_issues else "UNREADABLE"
            continue
        if spec.file in declared:
            decl = declared[spec.file]
            if (not isinstance(decl, dict) or not isinstance(decl.get("md5"), str)
                    or type(decl.get("rows")) is not int or decl["rows"] < 0):
                code = "MANIFEST_ENTRY_INVALID"
                issues.append(intake_issue(code, Severity.BLOCKING, Retryability.FIX_SOURCE,
                                           "manifest entry lacks a valid digest or row count",
                                           "Provide a valid manifest entry for this file.", spec.name))
                blocked[spec.name] = code
                continue
            if decl["md5"].lower() != art.md5:
                issues.append(intake_issue("INTEGRITY_DIGEST_MISMATCH", Severity.BLOCKING, Retryability.FIX_SOURCE,
                                     "byte digest differs from manifest", "Re-download the original export.",
                                     spec.name))
                blocked[spec.name] = "INTEGRITY_DIGEST_MISMATCH"
                continue
            if decl["rows"] != len(table.rows):
                issues.append(intake_issue("INTEGRITY_ROWCOUNT_MISMATCH", Severity.BLOCKING, Retryability.FIX_SOURCE,
                                     f"manifest declares {decl['rows']} records, parsed {len(table.rows)}",
                                     "Re-download the original export.", spec.name))
                blocked[spec.name] = "INTEGRITY_ROWCOUNT_MISMATCH"
                continue
            verified_collections.add(spec.name)
        tables[spec.name] = table
    return PackageIntake(profile, artifacts, tables, issues, blocked, not_received, manifest, verified_collections)
