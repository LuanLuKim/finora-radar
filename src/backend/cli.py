"""Command line: ingest a source package and publish one release per merchant.

    python -m backend.cli run --data <package dir> --out <dir> [--merchant MCH-xxx] [--as-of ISO]

Output: ``<out>/releases/<merchant>.json`` (canonical JSON) and ``<out>/summary.json``.
Buyer PII never reaches the output: releases carry record references, not field values.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from backend.common.canonical import canonical_json, to_plain
from backend.data_integration.service import ingest_package
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.engine import evaluate
from backend.financial_intelligence.model import Dim, IntegrityFailure
from backend.policy_catalog import build_policy

DEFAULT_AS_OF = "2026-12-02T23:59:59+07:00"   # [BTC] Appendix A evaluation cut-off


def run(data: str, out: str, merchant: str | None = None, as_of: str = DEFAULT_AS_OF,
        received_at: str | None = None) -> dict:
    t0 = time.perf_counter()
    as_of_dt = datetime.fromisoformat(as_of)
    recv = datetime.fromisoformat(received_at) if received_at else as_of_dt
    pkg = ingest_package(data, receipt_id="RCPT-CLI", received_at=recv,
                         merchants={merchant} if merchant else None)
    out_dir = Path(out)
    (out_dir / "releases").mkdir(parents=True, exist_ok=True)
    codes, primary, bank = Counter(), Counter(), Counter()
    totals = {"open_exposure_vnd": 0, "shortfall_vnd": 0, "excess_vnd": 0, "transit_vnd": 0,
              "customer_refund_gross_vnd": 0, "unknown_exposure_orders": 0}
    failures, merchants = {}, {}
    for mid, snap in sorted(pkg.snapshots.items()):
        ctx = EvaluationContext(snap, build_policy(snap), as_of_dt)
        try:
            rel = evaluate(ctx)
        except IntegrityFailure as e:
            failures[mid] = e.violations
            continue
        (out_dir / "releases" / f"{mid}.json").write_text(canonical_json(rel), encoding="utf-8")
        codes.update(f.code for f in rel.findings)
        primary.update(s.primary_code for s in rel.orders)
        bank.update(c.label for c in rel.bank_lines)
        for s in rel.orders:
            if s.open_exposure_vnd is None:
                totals["unknown_exposure_orders"] += 1
            else:
                totals["open_exposure_vnd"] += s.open_exposure_vnd
            totals["transit_vnd"] += s.transit_vnd
            totals["customer_refund_gross_vnd"] += s.customer_refund_gross_vnd
        fin = {f.finding_key: f for f in rel.findings}
        for i in rel.impact_items:
            f = fin.get(i.impact_key.rsplit(":", 2)[0])
            if f and f.is_exception and i.amount_vnd is not None:
                if i.dimension is Dim.SHORTFALL:
                    totals["shortfall_vnd"] += i.amount_vnd
                elif i.dimension is Dim.EXCESS:
                    totals["excess_vnd"] += i.amount_vnd
        merchants[mid] = {"release_id": rel.release_id, "orders": len(rel.orders),
                          "findings": len(rel.findings), "tasks": len(rel.verification_tasks)}
    summary = {
        "as_of": as_of, "merchants": merchants, "orders": sum(m["orders"] for m in merchants.values()),
        "findings_by_code": dict(sorted(codes.items())), "primary_by_code": dict(sorted(primary.items())),
        "bank_lines_by_label": dict(sorted(bank.items())), "totals": totals,
        "unexplained_residual_findings": codes.get("ENG_UNEXPLAINED_RESIDUAL", 0),
        "integrity": {"status": "failed" if failures else "passed", "failures": failures},
        "intake_blocking_issues": sum(1 for i in pkg.issues if i.severity.value == "blocking"),
    }
    (out_dir / "summary.json").write_text(json.dumps(to_plain(summary), ensure_ascii=False, indent=2,
                                                     sort_keys=True), encoding="utf-8")
    summary["elapsed_s"] = round(time.perf_counter() - t0, 2)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="backend.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="ingest a package and publish releases")
    r.add_argument("--data", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--merchant")
    r.add_argument("--as-of", default=DEFAULT_AS_OF)
    args = ap.parse_args(argv)
    s = run(args.data, args.out, args.merchant, args.as_of)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(f"orders={s['orders']} merchants={len(s['merchants'])} integrity={s['integrity']['status']} "
          f"residual={s['unexplained_residual_findings']} elapsed={s['elapsed_s']}s")
    print("primary:", ", ".join(f"{k}={v}" for k, v in sorted(s["primary_by_code"].items(), key=lambda x: -x[1])))
    print("totals:", s["totals"])
    return 0 if s["integrity"]["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
