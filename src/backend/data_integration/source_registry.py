"""SourceRegistry (feedback 3.2, L3 §4.1).

Answers "which sources *should* exist for this merchant?" so coverage does not
only check what happened to be uploaded. Expectation must come from declared
configuration (merchant channels, provider contracts, attested exports) or from
a dependency between collections (e.g. cash captures imply cash-drawer counts),
never from the mere absence of rows.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import Record, Window
from .profiles import SourceProfile

# collections every merchant in an order-to-cash scope must have (BTC profile)
CORE_EXPECTED = ("sales_orders", "order_lines", "payments", "refunds", "settlements", "settlement_lines",
                 "bank_statement", "bank_accounts", "ar_subledger", "gl_journal")
OPTIONAL = ("ops_tickets",)   # operational notes: never grant financial coverage


@dataclass(frozen=True)
class RegistryEntry:
    merchant_id: str
    collection: str
    expected: bool
    basis: str                 # why expected / not applicable (audit text, no PII)
    requested_window: Window
    attested_complete: bool    # a full export for this merchant+collection+window is attested
    empty_means_none: bool     # an attested export with 0 rows means "no activity", not "missing"
    not_applicable_when_unexpected: bool = False


@dataclass(frozen=True)
class SourceRegistry:
    entries: dict[tuple[str, str], RegistryEntry]
    merchants: tuple[str, ...]

    def entry(self, merchant_id: str, collection: str) -> RegistryEntry | None:
        return self.entries.get((merchant_id, collection))

    def for_merchant(self, merchant_id: str) -> list[RegistryEntry]:
        return [e for (m, _), e in sorted(self.entries.items()) if m == merchant_id]


def build_btc_registry(profile: SourceProfile, merchants: list[Record], contracts: list[Record],
                       payments: list[Record], manifest_present: bool,
                       verified_collections: set[str] | None = None) -> SourceRegistry:
    """Registry for the BTC package.

    Expectation rules (each recorded as ``basis``):
    * core collections are expected for every onboarded merchant;
    * ``cash_drawer_daily`` iff the merchant has a CASH contract or CASH captures;
    * ``cod_shipments`` iff the merchant has a COD contract or COD payments;
    * ``ops_tickets`` is optional (non-financial).
    The manifest attests a full export of the package window, so an expected
    collection with 0 rows is *attested empty*; without a manifest it is unknown.
    """
    entries: dict[tuple[str, str], RegistryEntry] = {}
    attested = bool(manifest_present and profile.full_export_attested)
    methods_by_contract: dict[str, set[str]] = {}
    for c in contracts:
        methods_by_contract.setdefault(c.merchant_id, set()).add(c.fields["method_code"])
    methods_by_payment: dict[str, set[str]] = {}
    for p in payments:
        method = p.get("method_code")
        if method == "COD" or (method == "CASH" and p.get("status") in ("success", "partial")):
            methods_by_payment.setdefault(p.merchant_id, set()).add(method)

    mids = tuple(sorted(m.fields["merchant_id"] for m in merchants))
    for mid in mids:
        cm, pm = methods_by_contract.get(mid, set()), methods_by_payment.get(mid, set())

        def add(coll: str, expected: bool, basis: str, conditional: bool = False) -> None:
            verified = attested and (verified_collections is None or coll in verified_collections)
            entries[(mid, coll)] = RegistryEntry(mid, coll, expected, basis, profile.declared_window,
                                                 verified and expected, verified, conditional)

        for coll in CORE_EXPECTED:
            add(coll, True, "core order-to-cash source for an onboarded merchant")
        if "CASH" in cm or "CASH" in pm:
            add("cash_drawer_daily", True, "merchant has a CASH contract or CASH captures")
        else:
            add("cash_drawer_daily", False, "no CASH contract and no CASH captures", conditional=True)
        if "COD" in cm or "COD" in pm:
            add("cod_shipments", True, "merchant has a COD carrier contract or COD payments")
        else:
            add("cod_shipments", False, "no COD carrier contract and no COD payments", conditional=True)
        for coll in OPTIONAL:
            add(coll, False, "operational notes; optional and never financial coverage")
    return SourceRegistry(entries, mids)
