"""Backend pipeline: source package -> C01 snapshots -> C02 releases -> presentation view models."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from backend.common.canonical import canonical_json
from backend.data_integration.models import (CollectionCoverage, CoverageStatus, IntakeIssue, NormalizedDataSnapshot,
                                            Record, Retryability, Severity, SourceArtifact, SourceRef, Window)
from backend.data_integration.profiles import BTC_PROFILE, DATE, INSTANT
from backend.data_integration.service import ingest_package
from backend.financial_intelligence.context import ENGINE_VERSION, EvaluationContext
from backend.financial_intelligence.engine import evaluate
from backend.financial_intelligence.model import FinancialStateRelease, IntegrityFailure
from backend.policy_catalog import build_policy
from backend.presentation.view_model import SCHEMA, merchant_bundle
from backend.financial_intelligence.publication import release_body

from backend.common.paths import DEFAULT_DATASET


@dataclass
class MerchantResult:
    merchant_id: str
    snapshot: NormalizedDataSnapshot
    release: FinancialStateRelease
    view: dict                     # merchant bundle + as_of / engine_version, stored as the database view payload
    context: EvaluationContext


@dataclass
class PipelineRun:
    results: list[MerchantResult]
    failures: dict[str, list]      # merchant -> integrity violations (no release published)


def run_pipeline(dataset: str | Path, as_of: datetime, merchants: set[str] | None = None) -> PipelineRun:
    pkg = ingest_package(dataset, receipt_id="RCPT-API", received_at=as_of, merchants=merchants)
    results, failures = [], {}
    for mid, snap in sorted(pkg.snapshots.items()):
        ctx = EvaluationContext(snap, build_policy(snap), as_of)
        try:
            result = evaluate_snapshot(ctx)
        except IntegrityFailure as exc:
            failures[mid] = list(exc.violations)
            continue
        results.append(result)
    return PipelineRun(results, failures)

def evaluate_snapshot(ctx: EvaluationContext) -> MerchantResult:
    release = evaluate(ctx)
    view = merchant_bundle(ctx, release)
    view.update(schema=SCHEMA, merchant_id=ctx.merchant_id, release_id=release.release_id,
                as_of=ctx.as_of.date().isoformat(), engine_version=ctx.engine_version)
    return MerchantResult(ctx.merchant_id, ctx.snapshot, release, view, ctx)

def committed_snapshot(payload: dict) -> NormalizedDataSnapshot:
    def collections(data):
        result = {}
        for name, rows in data.items():
            specs = next((item.fields for item in BTC_PROFILE.collections if item.name == name), ())
            dates = {spec.name: date.fromisoformat if spec.type == DATE else datetime.fromisoformat
                     for spec in specs if spec.type in {DATE, INSTANT}}
            result[name] = tuple(Record(**{**row, 'ref': SourceRef(**row['ref']),
                'tokens': tuple(row['tokens']), 'transforms': tuple(row['transforms']),
                'fields': {key: dates[key](value) if value is not None and key in dates else value
                           for key, value in row['fields'].items()}}) for row in rows)
        return result

    def window(value):
        return Window(date.fromisoformat(value['start']), date.fromisoformat(value['end'])) if value else None

    coverage = {name: CollectionCoverage(**{**row, 'status': CoverageStatus(row['status']),
        **{key: window(row[key]) for key in ('declared_window', 'usable_window')},
        **{key: date.fromisoformat(row[key]) if row[key] else None for key in ('observed_min', 'observed_max')},
        'reasons': tuple(row['reasons'])}) for name, row in payload['coverage'].items()}
    return NormalizedDataSnapshot(**{**payload, 'source_cutoff': date.fromisoformat(payload['source_cutoff']),
        'collections': collections(payload['collections']), 'reference_inputs': collections(payload['reference_inputs']),
        'coverage': coverage, 'evidence_refs': tuple(payload['evidence_refs']),
        'artifacts': tuple(SourceArtifact(**{**item, 'received_at': datetime.fromisoformat(item['received_at'])})
                           for item in payload['artifacts']),
        'issues': tuple(IntakeIssue(**{**item, 'severity': Severity(item['severity']),
                                    'retryability': Retryability(item['retryability'])}) for item in payload['issues'])})


def snapshot_body(snap: NormalizedDataSnapshot) -> dict:
    return {"snapshot_digest": snap.snapshot_digest, "semantic_digest": snap.semantic_digest,
            "payload": json.loads(canonical_json(snap))}


def view_body(result: MerchantResult) -> dict:
    return {"release_id": result.release.release_id,
            "snapshot_digest": result.release.input_versions.get("snapshot_digest", ""),
            "engine_version": result.view["engine_version"], "payload": result.view}


def publication_body(result: MerchantResult, expected: dict | None, receipt: dict | None = None) -> dict:
    return dict(expected=expected, snapshot=snapshot_body(result.snapshot), release=release_body(result.release),
                view=view_body(result), receipt=receipt)


__all__ = ["DEFAULT_DATASET", "ENGINE_VERSION", "MerchantResult", "PipelineRun", "release_body", "run_pipeline",
           "snapshot_body", "view_body"]
