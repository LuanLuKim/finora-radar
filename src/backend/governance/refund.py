"""Bind a human refund check to the outstanding charges in the signed release."""
from __future__ import annotations

import re

from backend.agents.pii import looks_personal
from backend.shared_state.errors import VersionConflict


def refundable_transactions(balance: dict | None) -> list[dict]:
    """Only C02 may allocate gross customer money to an original payment."""
    if (not balance or balance.get('status') != 'open' or balance.get('pending_vnd') != 0
            or balance.get('max_new_request_vnd') != balance.get('remaining_vnd')):
        return []
    transactions = []
    for part in balance.get('refund_allocations', ()):
        amount = part.get('remaining_vnd')
        if (not part.get('payment_id') or not part.get('provider_txn_id') or part.get('pending_vnd') != 0
                or type(amount) is not int or amount < 0
                or amount + part['settled_vnd'] != part['original_vnd']):
            return []
        if amount:
            transactions.append(dict(payment_id=part['payment_id'], provider_txn_id=part['provider_txn_id'],
                                     amount_vnd=amount))
    if (len({t['payment_id'] for t in transactions}) != len(transactions)
            or sum(t['amount_vnd'] for t in transactions) != balance['remaining_vnd']):
        return []
    return transactions


def checked_refund(mid: str, payload: dict, release, verification: dict | None) -> dict:
    """Recheck the immutable Z5 proposal and Z9 proof against the same active C02 release."""
    if (not release or not release.may_activate or release.merchant_id != mid
            or payload['release_id'] != release.release_id):
        raise VersionConflict('refresh refund evidence')
    if not isinstance(verification, dict) or set(verification) != {'reference', 'release_id', 'transactions'}:
        raise ValueError('refund verification required')
    if verification['release_id'] != release.release_id:
        raise VersionConflict('refund verification is stale')
    # Keep only a ticket identifier. Free-form approval notes are never shared as verification.
    ref = verification['reference']
    if (not isinstance(ref, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{2,63}', ref)
            or not re.search(r'[0-9]', ref) or re.search(r'[0-9]{9}', ref.replace('-', '').replace('_', ''))
            or looks_personal(ref)):
        raise ValueError('invalid verification reference')
    state = next((o for o in release.orders if o.merchant_id == mid and o.order_id == payload['case_key']), None)
    balance = state.refund_balance if state else None
    expected = refundable_transactions(balance)
    if not expected:
        raise VersionConflict('no eligible refund transactions')
    allocations = [{k: p[k] for k in ('payment_id', 'original_vnd', 'remaining_vnd')}
                   for p in balance['refund_allocations']]
    if (payload.get('amount_basis') != 'gross' or payload.get('obligation_kind') != 'refund_customer'
            or payload.get('refund_allocations') != allocations
            or not (payload.get('refund_remaining_vnd') == payload.get('recoverable_vnd')
                    == state.customer_refund_gross_vnd == balance['remaining_vnd'])):
        raise VersionConflict('refund proposal does not match the released allocations')
    supplied = verification['transactions']
    if supplied != expected or any(type(row['amount_vnd']) is not int for row in supplied):
        raise ValueError('refund transactions must match each outstanding charge')
    return dict(reference=ref, release_id=release.release_id, transactions=expected)


def refund_for_display(mid: str, payload: dict, release, verification: dict | None) -> dict | None:
    """A legacy signature without valid transaction evidence can only be returned for revision."""
    try:
        return checked_refund(mid, payload, release, verification)
    except (ValueError, VersionConflict):
        return None
