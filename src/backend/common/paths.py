"""Checkout-relative defaults shared by transport and domain code."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEFAULT_DATASET = REPO / "H4B S1_Round 2_Topic 2_dataset" / "ai-merchant-revenue-assurance"
