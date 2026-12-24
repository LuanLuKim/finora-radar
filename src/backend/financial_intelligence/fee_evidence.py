"""Reconstruct a single order fee claim from its exact released obligations."""

FEE_LABELS = {'payment_fee': 'Phí thanh toán', 'shipping_fee': 'Phí vận chuyển',
              'commission': 'Hoa hồng', 'withholding': 'Khoản khấu trừ'}


def fee_evidence(order, findings, obligation_ids, records, amount_vnd):
    """Restrict the proof to the signed components. Equal amounts are not identifiers."""
    if not order or not obligation_ids or not amount_vnd or amount_vnd <= 0:
        return []
    expected = order.expected
    if not getattr(expected, 'contract_id', None) or expected.rail_basis == 'domestic_fallback':
        return []
    pending = set(obligation_ids)
    rows = []
    for finding in findings:
        if (finding.scope_id != order.order_id or finding.code != 'FEE_OVERCHARGE'
                or finding.verification_status != 'record_backed' or not pending.intersection(finding.obligation_ids)):
            continue
        # DX-FEE-01 appends the ledger component as a suffix to the finding key.
        component = finding.finding_key.rsplit(':', 1)[-1]
        fee = (expected.components or {}).get(component)
        refs = [ref for ref in finding.evidence if ref.startswith('settlement_lines:')]
        if (component not in FEE_LABELS or fee is None or fee > 0 or not all(ref in records for ref in refs)
                or f'contracts:{expected.contract_id}' not in finding.evidence):
            return []
        lines = [ref for ref in refs if records[ref].get('line_type') == component]
        values = [records[ref].get('amount_vnd') for ref in lines]
        if not lines or any(type(value) is not int for value in values):
            return []
        actual = -sum(values)
        if actual + fee != finding.exposure_vnd or actual + fee <= 0:
            return []
        rows.append(dict(title=FEE_LABELS[component], line_refs=lines, actual_vnd=actual, expected_vnd=-fee,
                         difference_vnd=actual + fee, contract_id=expected.contract_id))
        pending.difference_update(finding.obligation_ids)
    return rows if not pending and sum(row['difference_vnd'] for row in rows) == amount_vnd else []
