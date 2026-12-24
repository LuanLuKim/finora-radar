"""Sandbox-only partner process profiles; never infer live contact or SLA."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

PARTNER_SOURCE = 'reference/merchant_provider_contracts.csv'

_PROCESS = {
    'COD': (('tracking_no', 'expected_remit_date'), 'carrier_expected_remit_date'),
    'ESCROW': (('channel_order_ref', 'settlement_id', 'bank_reference'), 'expected_settlement'),
    'CARD': (('provider_txn_id', 'provider_order_ref', 'settlement_id', 'bank_reference'), 'expected_settlement'),
    'EWALLET': (('provider_txn_id', 'provider_order_ref', 'settlement_id', 'bank_reference'), 'expected_settlement'),
    'QR_GATEWAY': (('provider_txn_id', 'provider_order_ref', 'settlement_id', 'bank_reference'), 'expected_settlement'),
    'VIETQR': (('bank_reference',), 'bank_receipt'),
    'TRANSFER': (('bank_reference',), 'bank_receipt'),
    'CASH': (('order_id',), 'store_cash_count'),
}


@dataclass(frozen=True)
class PartnerProfile:
    provider_code: str
    partner_type: str
    rails: tuple[str, ...]
    required_ids: tuple[str, ...]
    claim_unit: str
    claim_window: str = 'unknown'
    response_expectation: str = 'unknown'
    contact_channel: str | None = None
    source: str = PARTNER_SOURCE


def load_partner_profiles(dataset: str | Path) -> dict[tuple[str, str], PartnerProfile]:
    rails_by_partner: dict[tuple[str, str], set[str]] = {}
    with (Path(dataset) / PARTNER_SOURCE).open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            rails_by_partner.setdefault((row['provider_code'], row['method_code']), set()).add(row['rail_code'])
    return {key: PartnerProfile(provider, method, tuple(sorted(rails)), *_PROCESS.get(method, ((), 'unknown')))
            for key, rails in sorted(rails_by_partner.items()) for provider, method in (key,)}
