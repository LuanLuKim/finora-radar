"""Allowed action vocabulary; C05 must still check the case and its obligations."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from backend.contracts import ActionKind

AmountBasis = Literal['net', 'gross', 'none']


@dataclass(frozen=True)
class ActionSpec:
    action_code: str
    action_kind: ActionKind
    cause_codes: frozenset[str]
    involves_books: bool
    amount_basis: AmountBasis
    family: str
    rails: frozenset[str] = frozenset()
    channels: frozenset[str] = frozenset()


BOOK_CODES = frozenset({'FEE_NOT_ACCRUED', 'STALE_FEE_SCHEDULE', 'REFUND_NOT_SYNCED',
                        'PLATFORM_SUBSIDY_MISSING', 'COMMISSION_NOT_ACCRUED', 'WITHHOLDING_NOT_ACCRUED',
                        'ORDER_MAPPING_ERROR', 'TRANSFER_UNMATCHED', 'CASH_DRAWER_SHORT', 'ENG_BOOKS_MISMATCH'})
CARD_RAILS = frozenset({'CARD', 'CARD_DOM', 'CARD_INT'})
ESCROW_RAILS = frozenset({'ESCROW', 'GRAB', 'LAZADA', 'SFOOD', 'SHOPEE', 'TIKTOK'})

ACTIONS = MappingProxyType({item.action_code: item for item in (
    ActionSpec('no_action', 'no_action', frozenset(), False, 'none', 'monitor'),
    ActionSpec('wait_and_recheck', 'wait_and_recheck', frozenset({'IN_TRANSIT', 'SETTLEMENT_LATE', 'PROVIDER_HOLD'}),
               False, 'none', 'monitor'),
    ActionSpec('claim_cod', 'claim', frozenset({'COD_NOT_REMITTED'}), False, 'net', 'partner_claim',
               frozenset({'COD'})),
    ActionSpec('claim_payout', 'claim', frozenset({'SETTLEMENT_LATE', 'SHIPPING_OMITTED', 'FEE_OVERCHARGE'}),
               False, 'net', 'partner_claim'),
    ActionSpec('dispute_penalty', 'claim', frozenset({'PAYOUT_NETTING'}), False, 'net', 'partner_claim', ESCROW_RAILS),
    ActionSpec('provide_hold_evidence', 'request_data', frozenset({'PROVIDER_HOLD'}), False, 'none', 'hold_review'),
    ActionSpec('chargeback_response', 'chargeback_response', frozenset({'CHARGEBACK'}), False, 'net',
               'chargeback_response', CARD_RAILS),
    ActionSpec('refund_customer', 'refund', frozenset({'DUPLICATE_CAPTURE', 'CANCEL_NOT_REFUNDED'}),
               False, 'gross', 'customer_refund'),
    ActionSpec('collect_customer_balance', 'claim', frozenset({'PARTIAL_PAYMENT', 'FALSE_PAYMENT_SUCCESS'}),
               False, 'gross', 'customer_collection'),
    ActionSpec('adjust_invoice', 'book_correction', frozenset({'PARTIAL_PAYMENT', 'FALSE_PAYMENT_SUCCESS'}),
               True, 'gross', 'books_correction'),
    ActionSpec('correct_books', 'book_correction', BOOK_CODES, True, 'net', 'books_correction'),
    ActionSpec('investigate_pos', 'request_data', frozenset({'FALSE_PAYMENT_SUCCESS'}), False, 'none',
               'payment_review', channels=frozenset({'POS'})),
    ActionSpec('request_evidence', 'request_data', frozenset({'CASH_DRAWER_SHORT', 'PAYOUT_NETTING'}),
               False, 'none', 'evidence_review'),
)})


def get_action(action_code: str) -> ActionSpec | None:
    return ACTIONS.get(action_code)


def actions_for(cause_code: str, *, rail: str | None = None, channel: str | None = None) -> tuple[ActionSpec, ...]:
    """Return candidates; an omitted rail/channel does not narrow the catalog."""
    return tuple(item for item in ACTIONS.values()
                 if (not item.cause_codes or cause_code in item.cause_codes)
                 and (rail is None or not item.rails or rail in item.rails)
                 and (channel is None or not item.channels or channel in item.channels))
