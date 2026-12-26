"""S03 normalisation & lineage + record-level S04 checks.

Rules (C01 §1.3, A03): no silent repair, empty string -> null (never 0, never a
join key), keep sign/basis, keep raw value when a profile-allowed transform runs,
ids stay strings, no last-row-wins.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from .coverage import intake_issue
from .intake import RawTable
from .models import IntakeIssue, Record, Retryability, Severity, SourceRef
from .profiles import BPS, DATE, FLAG01, HOUR, INSTANT, INT, STR, VND, CollectionSpec, SourceProfile

_VIETNAM = timezone(timedelta(hours=7))

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
_INT_RE = re.compile(r"-?[0-9]+")


class FieldError(ValueError):
    def __init__(self, code: str, msg: str):
        super().__init__(msg)
        self.code = code


def parse_value(raw: str, ftype: str):
    if raw == "":
        return None
    if ftype == STR:
        return raw
    if ftype in (VND, INT, BPS, HOUR):
        if not _INT_RE.fullmatch(raw):
            raise FieldError("TYPE_NOT_INTEGER", f"expected integer ({ftype})")
        v = int(raw)
        if ftype == BPS and v < 0:
            raise FieldError("NEGATIVE_BPS", "basis points must be >= 0")
        if ftype == HOUR and not 0 <= v <= 24:
            raise FieldError("HOUR_OUT_OF_RANGE", "hour must be within 0..24")
        return v
    if ftype == FLAG01:
        if raw not in ("0", "1"):
            raise FieldError("TYPE_NOT_FLAG", "expected 0/1")
        return raw == "1"
    if ftype == DATE:
        try:
            return date.fromisoformat(raw)
        except ValueError as exc:
            raise FieldError("TYPE_NOT_DATE", "expected YYYY-MM-DD") from exc
    if ftype == INSTANT:
        try:
            t = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise FieldError("TYPE_NOT_INSTANT", "expected ISO-8601 instant") from exc
        if t.utcoffset() is None:
            # never invent an offset (C01 A03.2)
            raise FieldError("INSTANT_WITHOUT_OFFSET", "timestamp has no UTC offset")
        # Same instant on the shop's clock: its date picks the contract version and the payout day.
        return t.astimezone(_VIETNAM)
    raise FieldError("UNKNOWN_TYPE", ftype)


def extract_tokens(text: str | None) -> tuple[str, ...]:
    """Explicit reference tokens: alphanumeric runs mixing letters and digits.

    Generic tokenisation only; C01 does not decide what a token refers to.
    """
    if not text:
        return ()
    out = []
    for tok in _TOKEN_RE.findall(text):
        if any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok):
            out.append(tok.upper())
    return tuple(dict.fromkeys(out))


@dataclass
class RowStats:
    seen: int = 0
    accepted: int = 0
    duplicate: int = 0
    quarantined: int = 0
    out_of_scope: int = 0

    def validate(self) -> None:
        if self.seen != self.accepted + self.duplicate + self.quarantined + self.out_of_scope:
            raise ValueError("row dispositions do not account for all seen records")


@dataclass
class NormalizedBatch:
    records: dict[str, list[Record]] = field(default_factory=dict)          # collection -> usable records
    issues: list[IntakeIssue] = field(default_factory=list)
    stats: dict[tuple[str, str], RowStats] = field(default_factory=lambda: defaultdict(RowStats))  # (merchant, coll)
    unscoped_quarantine: dict[str, int] = field(default_factory=lambda: defaultdict(int))


def _q(batch: NormalizedBatch, code: str, spec: CollectionSpec, merchant: str | None, locator: str, detail: str,
       remediation: str = "Correct the source row and re-send the export.", sev=Severity.LIMITING) -> None:
    batch.issues.append(intake_issue(code, sev, Retryability.FIX_SOURCE, detail, remediation,
                                     spec.name, merchant, locator))
    if merchant:
        batch.stats[(merchant, spec.name)].quarantined += 1
    else:
        batch.unscoped_quarantine[spec.name] += 1


def normalize_table(table: RawTable, profile: SourceProfile, batch: NormalizedBatch,
                    parent_index: dict[str, list[str]] | None = None) -> None:
    """Normalise one table into ``batch``. ``parent_index`` maps parent key -> merchants."""
    spec = table.spec
    candidates: dict[tuple[str | None, str], list[Record]] = defaultdict(list)
    for raw in table.rows:
        locator = raw.get("__locator__", "?")
        if raw.get("__malformed__"):
            _q(batch, "ROW_MALFORMED", spec, None, locator, "record could not be split into columns")
            continue
        fields: dict = {}
        transforms: list[str] = []
        tokens: list[str] = []
        error = None
        for fs in spec.fields:
            # Absent extensions must not change the identity of an old reference package.
            if spec.role == "reference" and fs.optional and fs.name not in raw:
                continue
            rv = raw.get(fs.name, "")
            if fs.trim and rv != rv.strip():
                transforms.append(f"TRIM:{fs.name}")
                fields[f"{fs.name}__raw"] = rv
                rv = rv.strip()
            try:
                v = parse_value(rv, fs.type)
            except FieldError as exc:
                error = (exc.code, f"field {fs.name}: {exc}")
                break
            if v is None and (fs.required or fs.name in spec.key_fields):
                error = ("REQUIRED_FIELD_NULL", f"field {fs.name} is required")
                break
            fields[fs.name] = v
            if fs.tokens:
                tokens.extend(extract_tokens(v))
        # tenant scope
        merchant = None
        if spec.global_reference:
            merchant = None
        elif spec.merchant_field:
            merchant = raw.get(spec.merchant_field, "")
            if spec.field(spec.merchant_field).trim:
                merchant = merchant.strip()
            merchant = merchant or None
        elif spec.parent:
            fk = raw.get(spec.parent[1], "")
            if spec.field(spec.parent[1]).trim:
                fk = fk.strip()
            owners = (parent_index or {}).get(fk, []) if fk else []
            if len(owners) == 1:
                merchant = owners[0]
            elif error is None:
                code = "ORPHAN_PARENT" if not owners else "AMBIGUOUS_PARENT_SCOPE"
                _q(batch, code, spec, None, locator,
                   f"cannot inherit merchant scope from {spec.parent[0]}.{spec.parent[2]}")
                continue
        if merchant is not None or spec.global_reference:
            pass
        elif error is None:
            _q(batch, "MISSING_MERCHANT_SCOPE", spec, None, locator, "record has no merchant scope")
            continue
        if merchant:
            batch.stats[(merchant, spec.name)].seen += 1
        if error is not None:
            _q(batch, error[0], spec, merchant, locator, error[1])
            continue
        key = "|".join(str(fields[k]) for k in spec.key_fields)
        rec = Record(
            collection=spec.name,
            key=key,
            merchant_id=merchant,
            fields=fields,
            ref=SourceRef(profile.system, spec.name, key, merchant, table.artifact.sha256, locator,
                          profile.mapping_version),
            transforms=tuple(transforms),
            tokens=tuple(dict.fromkeys(tokens)),
        )
        candidates[(merchant, key)].append(rec)

    usable = batch.records.setdefault(spec.name, [])
    for recs in candidates.values():
        first = recs[0]
        payload = first.business_payload()
        if all(rec.business_payload() == payload for rec in recs[1:]):
            usable.append(first)
            if first.merchant_id:
                batch.stats[(first.merchant_id, spec.name)].accepted += 1
                batch.stats[(first.merchant_id, spec.name)].duplicate += len(recs) - 1
            continue
        # same identity, different payload inside one export: never last-row-wins
        for r in recs:
            _q(batch, "IDENTITY_CONFLICT", spec, r.merchant_id, r.ref.locator,
               f"identity {spec.key_fields} repeated with different payload",
               "Source must clarify which revision is valid.")


def normalize_package(tables: dict[str, RawTable], profile: SourceProfile) -> NormalizedBatch:
    batch = NormalizedBatch()
    ordered = sorted(tables.values(), key=lambda t: (t.spec.parent is not None, t.spec.name))
    for table in ordered:
        parent_index = None
        if table.spec.parent:
            parent_coll, _, parent_key = table.spec.parent
            parent_index = defaultdict(list)
            for r in batch.records.get(parent_coll, []):
                pk = r.fields.get(parent_key)
                if pk is not None and r.merchant_id not in parent_index[pk]:
                    parent_index[pk].append(r.merchant_id)
        normalize_table(table, profile, batch, parent_index)
    return batch
