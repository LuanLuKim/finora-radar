"""Versioned source profiles (C01 S02, L3 §4).

A profile declares per collection: layout, keys, types, nullability, allowed
normalisations, tenant scoping, time semantics and the ingestion mode. Adapters
never guess semantics that the profile does not declare.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .models import IngestionMode, Window

# field types understood by the normaliser
STR, VND, INT, BPS, INSTANT, DATE, FLAG01, HOUR = "str", "vnd", "int", "bps", "instant", "date", "flag01", "hour"


@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: str = STR
    required: bool = False        # value must be non-null for the record to be usable
    trim: bool = False            # profile allows strip() (kept raw value + rule id)
    tokens: bool = False          # extract explicit reference tokens from this free-text field
    pii: bool = False             # masked in diagnostics; never in issue details
    optional: bool = False        # the export may leave the whole column out


@dataclass(frozen=True)
class CollectionSpec:
    name: str
    file: str
    key_fields: tuple[str, ...]
    fields: tuple[FieldSpec, ...]
    role: str                                  # transaction | reference | metadata | operational
    ingestion_mode: IngestionMode
    merchant_field: str | None = "merchant_id"
    parent: tuple[str, str, str] | None = None  # (parent collection, local fk field, parent key field)
    time_field: str | None = None              # field giving observed business-time bounds
    time_semantics: str = "event"              # event | final_only | reference
    global_reference: bool = False             # shared reference data (no merchant scope)

    def field(self, name: str) -> FieldSpec:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(name)

    @property
    def column_names(self) -> tuple[str, ...]:
        """Default export header. Reference extensions appear only when supplied."""
        return self.export_columns(())

    def export_columns(self, rows) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields if self.role != 'reference' or not f.optional
                     or any(f.name in row for row in rows))


@dataclass(frozen=True)
class SourceProfile:
    profile_id: str
    version: str
    system: str
    timezone: str
    encoding: str
    collections: tuple[CollectionSpec, ...]
    manifest_file: str | None
    declared_window: Window
    source_cutoff: date
    full_export_attested: bool        # manifest attests a full export for every merchant in the package
    lane_excluded: tuple[str, ...] = field(default=())   # answer/practice files that must never enter a snapshot

    def spec(self, name: str) -> CollectionSpec:
        for c in self.collections:
            if c.name == name:
                return c
        raise KeyError(name)

    @property
    def mapping_version(self) -> str:
        return f"{self.profile_id}@{self.version}"


def F(name, type=STR, **kw) -> FieldSpec:  # noqa: A002 - short constructor for tables below
    return FieldSpec(name, type, **kw)


FR = IngestionMode.FULL_REPLACE

# ---------------------------------------------------------------------------- BTC profile
# [DATA] Hack4Biz sandbox package. Layout and semantics come from docs/data-dictionary.md.
BTC_COLLECTIONS: tuple[CollectionSpec, ...] = (
    CollectionSpec("merchants", "data/merchants.csv", ("merchant_id",), (
        F("merchant_id", required=True), F("legal_name", pii=False), F("trade_name"), F("business_type", required=True),
        F("mst", pii=True), F("industry_code"), F("industry_name"), F("city"), F("district"), F("address", pii=True),
        F("vat_registered", FLAG01), F("size_band"), F("bank_name"), F("bank_account_no", pii=True),
        F("bank_account_name", pii=True), F("contact_email", pii=True), F("onboarded_date", DATE), F("channels"),
    ), role="metadata", ingestion_mode=FR, time_semantics="final_only"),
    CollectionSpec("sales_orders", "data/sales_orders.csv", ("order_id",), (
        F("order_id", required=True), F("merchant_id", required=True), F("channel_code", required=True),
        F("channel_order_ref", trim=True), F("order_time", INSTANT, required=True), F("fulfillment_status"),
        F("promise_deliver_by", INSTANT), F("delivered_at", INSTANT), F("cancelled_at", INSTANT),
        F("oms_payment_status"), F("oms_settlement_status"), F("oms_paid_amount_vnd", VND), F("currency", required=True),
        F("gmv_vnd", VND, required=True), F("discount_merchant_vnd", VND), F("discount_platform_vnd", VND),
        F("shipping_customer_vnd", VND), F("shipping_merchant_vnd", VND), F("seller_basis_vnd", VND),
        F("customer_payable_vnd", VND), F("vat_rate_bps", BPS), F("vat_base_vnd", VND), F("vat_amount_vnd", VND),
        F("einvoice_status"), F("einvoice_form"), F("einvoice_series"), F("einvoice_number"),
        F("einvoice_issued_at", INSTANT), F("customer_name", pii=True), F("customer_phone_masked", pii=True),
        F("ship_city"), F("note"),
    ), role="transaction", ingestion_mode=FR, time_field="order_time", time_semantics="final_only"),
    CollectionSpec("order_lines", "data/order_lines.csv", ("line_id",), (
        F("line_id", required=True), F("order_id", required=True), F("sku"), F("product_name"), F("qty", INT),
        F("unit_price_vnd", VND), F("line_amount_vnd", VND),
    ), role="transaction", ingestion_mode=FR, merchant_field=None,
        parent=("sales_orders", "order_id", "order_id"), time_semantics="final_only"),
    CollectionSpec("payments", "data/payments.csv", ("payment_id",), (
        F("payment_id", required=True), F("merchant_id", required=True), F("order_id"), F("channel_code"),
        F("provider_code", required=True), F("method_code", required=True), F("provider_txn_id"),
        F("provider_order_ref", trim=True), F("initiated_at", INSTANT, required=True), F("completed_at", INSTANT),
        F("status", required=True), F("amount_vnd", VND, required=True), F("fee_vnd", VND), F("net_vnd", VND),
        F("payer_name", pii=True), F("description", tokens=True), F("failure_reason"),
    ), role="transaction", ingestion_mode=FR, time_field="initiated_at", time_semantics="final_only"),
    CollectionSpec("refunds", "data/refunds.csv", ("refund_id",), (
        F("refund_id", required=True), F("payment_id"), F("order_id"), F("merchant_id", required=True),
        F("provider_refund_id"), F("requested_at", INSTANT), F("completed_at", INSTANT), F("status", required=True),
        F("amount_vnd", VND, required=True), F("reason_code"), F("reason_text"),
    ), role="transaction", ingestion_mode=FR, time_field="requested_at"),
    CollectionSpec("cod_shipments", "data/cod_shipments.csv", ("shipment_id",), (
        F("shipment_id", required=True), F("order_id"), F("merchant_id", required=True), F("carrier", required=True),
        F("tracking_no"), F("picked_at", INSTANT), F("delivered_at", INSTANT), F("cod_amount_vnd", VND, required=True),
        F("carrier_fee_vnd", VND), F("expected_remit_date", DATE), F("remittance_status"), F("remitted_at", INSTANT),
    ), role="transaction", ingestion_mode=FR, time_field="picked_at", time_semantics="final_only"),
    CollectionSpec("settlements", "data/settlements.csv", ("settlement_id",), (
        F("settlement_id", required=True), F("merchant_id", required=True), F("provider_code", required=True),
        F("settlement_date", DATE), F("status"), F("gross_credit_vnd", VND), F("gross_debit_vnd", VND),
        F("net_vnd", VND, required=True), F("bank_reference"), F("bank_account_no", pii=True), F("paid_out_at", INSTANT),
    ), role="transaction", ingestion_mode=FR, time_field="settlement_date"),
    CollectionSpec("settlement_lines", "data/settlement_lines.csv", ("line_id",), (
        F("line_id", required=True), F("settlement_id", required=True), F("merchant_id", required=True),
        F("provider_code"), F("channel_order_ref", trim=True), F("provider_txn_id"), F("line_type", required=True),
        F("amount_vnd", VND, required=True), F("description", tokens=True),
    ), role="transaction", ingestion_mode=FR),
    CollectionSpec("bank_statement", "data/bank_statement.csv", ("statement_line_id",), (
        F("statement_line_id", required=True), F("merchant_id", required=True), F("bank_name"),
        F("account_no", pii=True), F("booking_date", DATE, required=True), F("value_date", DATE),
        F("amount_vnd", VND, required=True), F("balance_after_vnd", VND), F("counterparty", pii=True),
        F("description", tokens=True), F("bank_ref"), F("end_to_end_id"), F("transaction_at", INSTANT, optional=True),
    ), role="transaction", ingestion_mode=FR, time_field="booking_date"),
    CollectionSpec("bank_accounts", "data/bank_accounts.csv", ("merchant_id", "account_no"), (
        F("merchant_id", required=True), F("bank_name"), F("account_no", required=True, pii=True),
        F("account_name", pii=True), F("currency"), F("opening_date", DATE), F("opening_balance_vnd", VND),
    ), role="metadata", ingestion_mode=FR),
    CollectionSpec("gl_journal", "data/gl_journal.csv", ("journal_id", "line_no"), (
        F("journal_id", required=True), F("line_no", INT, required=True), F("merchant_id", required=True),
        F("order_id"), F("posted_at", INSTANT), F("account_code", required=True), F("debit_vnd", VND),
        F("credit_vnd", VND), F("memo"),
    ), role="transaction", ingestion_mode=FR, time_field="posted_at", time_semantics="final_only"),
    CollectionSpec("ar_subledger", "data/ar_subledger.csv", ("merchant_id", "order_id"), (
        F("merchant_id", required=True), F("order_id", required=True), F("invoice_ar_vnd", VND),
        F("vat_amount_vnd", VND), F("revenue_511_vnd", VND), F("fee_booked_vnd", VND),
        F("commission_booked_vnd", VND), F("withholding_booked_vnd", VND), F("shipping_expense_booked_vnd", VND),
        F("bank_booked_vnd", VND), F("cash_booked_vnd", VND), F("open_ar_vnd", VND), F("liability_3387_vnd", VND),
        F("updated_at", INSTANT),
    ), role="transaction", ingestion_mode=FR, time_semantics="final_only"),
    CollectionSpec("cash_drawer_daily", "data/cash_drawer_daily.csv", ("merchant_id", "business_date"), (
        F("merchant_id", required=True), F("business_date", DATE, required=True), F("expected_cash_vnd", VND),
        F("counted_cash_vnd", VND), F("variance_vnd", VND), F("note"),
    ), role="transaction", ingestion_mode=FR, time_field="business_date"),
    CollectionSpec("ops_tickets", "data/ops_tickets.csv", ("ticket_id",), (
        F("ticket_id", required=True), F("merchant_id", required=True), F("order_id"), F("opened_at", INSTANT),
        F("updated_at", INSTANT), F("status"), F("priority"), F("assigned_team"), F("symptom"),
        F("amount_claimed_vnd", VND), F("latest_note"),
    ), role="operational", ingestion_mode=FR, time_field="opened_at", time_semantics="final_only"),
    # ---- reference inputs (handed to the policy catalogue, never coverage for transactions)
    CollectionSpec("merchant_provider_contracts", "reference/merchant_provider_contracts.csv", ("contract_id",), (
        F("contract_id", required=True), F("merchant_id", required=True), F("rail_code", required=True),
        F("provider_code", required=True), F("method_code", required=True), F("effective_from", DATE, required=True),
        F("effective_to", DATE), F("percent_bps", BPS), F("fixed_fee_vnd", VND), F("commission_bps", BPS),
        F("payment_fee_bps", BPS), F("withholding_bps", BPS), F("sla_business_days", INT), F("cutoff_hour", HOUR),
        F("notes"), F("min_vnd", VND, optional=True), F("max_vnd", VND, optional=True),
        F("received_at", INSTANT, optional=True), F("supersedes", optional=True),
    ), role="reference", ingestion_mode=FR, time_semantics="reference"),
    CollectionSpec("sla_policies", "reference/sla_policies.csv", ("provider_code", "method_code"), (
        F("provider_code", required=True), F("method_code", required=True), F("sla_business_days", INT),
        F("cutoff_hour_local", HOUR), F("grace_business_days", INT), F("rule_vi"),
    ), role="reference", ingestion_mode=FR, merchant_field=None, time_semantics="reference", global_reference=True),
    CollectionSpec("chart_of_accounts", "reference/chart_of_accounts.csv", ("account_code",), (
        F("account_code", required=True), F("account_name"),
    ), role="reference", ingestion_mode=FR, merchant_field=None, time_semantics="reference", global_reference=True),
    CollectionSpec("root_causes", "reference/root_causes.csv", ("root_cause_code",), (
        F("root_cause_code", required=True), F("is_exception", FLAG01), F("difficulty"), F("loss_stage"),
        F("default_owner"), F("name_vi"), F("definition_vi"), F("default_action_vi"),
    ), role="reference", ingestion_mode=FR, merchant_field=None, time_semantics="reference", global_reference=True),
)

BTC_PROFILE = SourceProfile(
    profile_id="btc-h4b-s1-r2-t2",
    version="1.0.0",
    system="btc_sandbox",
    timezone="Asia/Ho_Chi_Minh",
    encoding="utf-8-sig",   # 16/18 files carry a UTF-8 BOM; utf-8-sig accepts both
    collections=BTC_COLLECTIONS,
    manifest_file="data/_manifest.json",
    declared_window=Window(date(2026, 9, 1), date(2026, 12, 2)),
    source_cutoff=date(2026, 12, 2),
    full_export_attested=True,
    lane_excluded=("practice_set/", "samples/"),
)
