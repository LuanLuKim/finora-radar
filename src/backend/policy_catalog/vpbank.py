"""Parse the competition's dated snapshot without treating it as a market quote."""
from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import TypedDict

VPBANK_SOURCE = 'docs/vpbank-merchant-services-snapshot.md'
QR_PAYMENT_SOURCE = 'https://www.vpbank.com.vn/uu-dai/sme/mot-ma-qr-quan-ly-da-phuong-thuc-thanh-toan'
_PRODUCTS = {'MerchantQR': 'MerchantQR', 'POS': 'POS/SmartPOS', 'SoftPOS': 'SoftPOS', 'EcomPay': 'EcomPay'}


class VPBankProfile(TypedDict):
    product: str
    name: str
    description: str
    methods: tuple[str, ...]
    channels: tuple[str, ...]
    fee: str
    settlement_sla: str
    eligibility: str
    reconciliation_export: str
    source: str
    as_of: str


def _codes(text: str, field: str) -> tuple[str, ...]:
    match = re.search(rf'`{field}`\s*=\s*([A-Z_]+(?:\s*,\s*[A-Z_]+)*)', text)
    return tuple(code.strip() for code in match[1].split(',')) if match else ()


def parse_vpbank_snapshot(markdown: str, *, source: str = VPBANK_SOURCE) -> dict[str, VPBankProfile]:
    intro = markdown.split('|', 1)[0]
    match = re.search(r'\b\d{2}/\d{2}/\d{4}\b', intro)
    if match is None:
        raise ValueError('VPBank snapshot has no source date')
    snapshot_date = datetime.strptime(match[0], '%d/%m/%Y').date().isoformat()
    profiles: dict[str, VPBankProfile] = {}
    for line in markdown.splitlines():
        line = line.strip()
        if not line.startswith('|') or not line.endswith('|'):
            continue
        cells = [cell.strip() for cell in line[1:-1].split('|')]
        if len(cells) != 3 or not cells[0]:
            continue
        name, description, analogous = cells
        product = _PRODUCTS.get(name.split()[0])
        if product is None:
            continue
        if product in profiles:
            raise ValueError(f'duplicate VPBank product: {product}')
        profiles[product] = VPBankProfile(
            product=product, name=name, description=description, methods=_codes(analogous, 'method_code'),
            channels=_codes(analogous, 'channel_code'), fee='unknown', settlement_sla='unknown', eligibility='unknown',
            reconciliation_export='unknown', source=source, as_of=snapshot_date)
    if not profiles:
        raise ValueError('VPBank snapshot has no recognized product rows')
    return profiles


def load_vpbank_profiles(dataset: str | Path | None = None) -> dict[str, VPBankProfile]:
    if dataset is None:
        from backend.common.paths import DEFAULT_DATASET

        dataset = os.environ.get('FINORA_DATASET') or DEFAULT_DATASET
    return parse_vpbank_snapshot((Path(dataset) / VPBANK_SOURCE).read_text(encoding='utf-8-sig'))


# A fixed projection of the dated snapshot. Never send catalogue prose or fee estimates to C05.
_CAPABILITIES = {
    'MerchantQR': ('một mã qr tĩnh hoặc động nhận chuyển khoản',
                   'Nhận chuyển khoản qua mã QR tĩnh hoặc động.'),
    'POS/SmartPOS': ('máy để bàn và máy không dây, nhận thẻ chip, thẻ từ, thẻ không tiếp xúc',
                     'Nhận thẻ chip, thẻ từ và thẻ không tiếp xúc tại quầy.'),
    'EcomPay': ('cổng nhận thẻ và ví điện tử cho website',
                'Cổng nhận thẻ và ví điện tử trên website.'),
}


def service_reference(channel: str, method: str, *, dataset=None, profiles: dict | None = None) -> dict | None:
    """Return one channel-compatible product fact, never an offer or an existing contract."""
    if channel not in ('WEB', 'POS', 'SOCIAL'):
        return None
    if method in ('VIETQR', 'TRANSFER'):
        product = 'MerchantQR'
    elif channel == 'WEB' and method in ('CARD', 'EWALLET', 'QR_GATEWAY'):
        product = 'EcomPay'
    elif channel == 'POS' and method == 'CARD':
        product = 'POS/SmartPOS'
    else:
        return None
    phrase, capability = _CAPABILITIES[product]
    try:
        if profiles is None:
            profiles = load_vpbank_profiles(dataset)
        profile = profiles.get(product)
        if (not profile or profile['product'] != product or profile['source'] != VPBANK_SOURCE
                or method not in profile['methods'] or (profile['channels'] and channel not in profile['channels'])
                or not profile['description'].casefold().startswith(phrase)):
            return None
        observed = datetime.strptime(profile['as_of'], '%Y-%m-%d').date().isoformat()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    unknowns = ['fee', 'settlement_sla', 'eligibility', 'reconciliation_export']
    if method in ('TRANSFER', 'EWALLET', 'QR_GATEWAY'):
        unknowns.append('same_payment_flow')
    return dict(product=product, channel=channel, method=method, source=VPBANK_SOURCE, as_of=observed,
                capability_vi=capability, unknowns=unknowns)


def future_qr_reference(channel: str, method: str, *, profiles=None) -> dict | None:
    """A different acceptance flow for C07. Never a direct wallet service or a historical fee record."""
    if (channel, method) != ('POS', 'EWALLET'):
        return None
    qr = service_reference(channel, 'VIETQR', profiles=profiles)
    if not qr:
        return None
    # VPBank's dated QR Payment page documents tracking QR transactions. The promotion
    # on the same page is not evidence of the shop's fee or the fields in its report.
    return dict(product=qr['product'], channel=channel, method=method, alternative_method='VIETQR',
                fit='different_payment_flow', scope='future_qr_payments_only',
                source=QR_PAYMENT_SOURCE, as_of='2026-01-01',
                capability_vi='VPBank NEOBiz hỗ trợ tạo mã QR tĩnh hoặc động. Cửa hàng có thể theo dõi '
                              'giao dịch qua mã QR khi phát sinh để đối soát.',
                unknowns=[*qr['unknowns'], 'fee_breakdown_per_transaction', 'same_payment_flow',
                          'customer_acceptance', 'order_reference', 'accounting_integration'])
