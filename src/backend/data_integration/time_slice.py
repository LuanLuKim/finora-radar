"""Conservative event-time replay of the normalized BTC export."""
from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .models import CollectionCoverage, CoverageStatus, NormalizedDataSnapshot, Record, Window
from .snapshot import seal


_EVENT_FIELDS = {
    "merchants": ("onboarded_date",), "sales_orders": ("order_time",),
    "payments": ("initiated_at", "completed_at"), "refunds": ("requested_at", "completed_at"),
    "cod_shipments": ("picked_at",), "settlements": ("settlement_date",),
    "bank_statement": ("booking_date",), "bank_accounts": ("opening_date",),
    "gl_journal": ("posted_at",), "ar_subledger": ("updated_at",),
    "cash_drawer_daily": ("business_date",), "ops_tickets": ("opened_at", "updated_at"),
}
_PARENTS = {"order_lines": ("sales_orders", "order_id"),
            "settlement_lines": ("settlements", "settlement_id")}


def _visible(value: date | datetime | None, cutoff: datetime) -> bool:
    if isinstance(value, datetime):
        return value <= cutoff
    return value is not None and value <= cutoff.date()


def _trim_state(row: Record, cutoff: datetime) -> Record:
    fields = dict(row.fields)
    redact: tuple[str, ...] = ()
    if row.collection == "sales_orders":
        delivered = _visible(row.get("delivered_at"), cutoff)
        cancelled = _visible(row.get("cancelled_at"), cutoff)
        fields["fulfillment_status"] = "cancelled" if cancelled else "delivered" if delivered else None
        redact = ("delivered_at", "cancelled_at", "einvoice_issued_at")
        if not _visible(row.get("einvoice_issued_at"), cutoff):
            fields.update(einvoice_status=None, einvoice_form=None, einvoice_series=None, einvoice_number=None)
        fields.update(oms_payment_status=None, oms_settlement_status=None, oms_paid_amount_vnd=None)
    elif row.collection == "cod_shipments":
        redact = ("delivered_at", "remitted_at")
        fields["remittance_status"] = "remitted" if _visible(row.get("remitted_at"), cutoff) else None
    elif row.collection == "settlements" and not _visible(row.get("paid_out_at"), cutoff):
        fields.update(paid_out_at=None, bank_reference=None, status=None)
    for field in redact:
        if not _visible(row.get(field), cutoff):
            fields[field] = None
    return replace(row, fields=fields)


def _coverage(row: CollectionCoverage, cutoff: date, count: int) -> CollectionCoverage:
    def clip(window: Window | None) -> Window | None:
        return Window(window.start, min(window.end, cutoff)) if window and window.start <= cutoff else None

    usable = clip(row.usable_window)
    status = row.status if usable or row.status != CoverageStatus.COMPLETE else CoverageStatus.UNKNOWN
    return replace(row, status=status, attested_complete=status == CoverageStatus.COMPLETE,
                   usable_window=usable, declared_window=clip(row.declared_window),
                   rows_seen=count, rows_accepted=count, observed_min=None, observed_max=None,
                   rows_duplicate=0, rows_quarantined=0, rows_out_of_scope=0, rows_expected=None)


def slice_snapshot(snapshot: NormalizedDataSnapshot, cutoff: datetime) -> NormalizedDataSnapshot:
    """Pin event-time rows, inherited child times and effective-dated contract inputs."""
    if cutoff.tzinfo is None:
        raise ValueError("snapshot cutoff must be offset-aware")
    cutoff = cutoff.astimezone(ZoneInfo(snapshot.timezone))
    collections = {}
    for name, records in snapshot.collections.items():
        fields = _EVENT_FIELDS.get(name, ())
        collections[name] = tuple(
            _trim_state(row, cutoff) for row in records
            if fields and _visible(row.get(fields[0]), cutoff)
            and all(not row.get(field) or _visible(row.get(field), cutoff) for field in fields[1:])
        )
    for name, (parent, field) in _PARENTS.items():
        keys = {row.key for row in collections.get(parent, ())}
        if name in collections:
            collections[name] = tuple(row for row in snapshot.records(name) if row.get(field) in keys)
    references = dict(snapshot.reference_inputs)
    if "merchant_provider_contracts" in references:
        references["merchant_provider_contracts"] = tuple(
            row for row in references["merchant_provider_contracts"] if _visible(row.get("effective_from"), cutoff)
            and (row.get("received_at") is None or _visible(row.get("received_at"), cutoff)))
    coverage = {name: _coverage(row, cutoff.date(), len(collections.get(name, ())))
                for name, row in snapshot.coverage.items()}
    return seal(replace(snapshot, source_cutoff=min(snapshot.source_cutoff, cutoff.date()),
                        collections=collections, reference_inputs=references, coverage=coverage,
                        issues=(), evidence_refs=()))
