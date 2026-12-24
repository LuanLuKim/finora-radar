"""Demo identities, store memberships and validation of editable contact fields."""
from __future__ import annotations

import re
from pathlib import Path

ACCOUNT_ID = "ACC-LEHA"
DEMO_ACCOUNTANTS = ('ACC-MAI', 'ACC-KHOA')
# Identity seeded once into the database. The dataset has no user accounts of its own;
# which stores it owns or manages is deployment configuration (FINORA_ACCOUNT_STORES).
DEMO_PROFILE = {"name": "Lê Hà", "email": "leha@merchant.example"}
DEMO_PROFILES = {
    ACCOUNT_ID: DEMO_PROFILE,
    'ACC-MAI': {'name': 'Nguy\u1ec5n Thu Mai', 'email': 'mai@merchant.example'},
    'ACC-KHOA': {'name': 'Ph\u1ea1m Minh Khoa', 'email': 'khoa@merchant.example'},
}
ACCESS = ('owner', 'manager', 'accountant')

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MAX_EMAIL = 254
MAX_ADDRESS = 200


def parse_stores(spec: str) -> tuple[tuple[str, str], ...]:
    """``"<id>:owner,<id>:manager"`` -> ``((id, access), …)``; access defaults to owner."""
    pairs = []
    for item in filter(None, (part.strip() for part in spec.split(","))):
        mid, _, access = item.partition(":")
        access = access or "owner"
        if access not in ACCESS:
            raise ValueError(f"unknown access {access!r} in {item!r}")
        pairs.append((mid, access))
    return tuple(pairs)


DEMO_STORES = parse_stores(Path(__file__).with_name('demo-stores.txt').read_text(encoding='utf-8'))


def clean_contact(body: dict) -> dict:
    """``{contactEmail, address}`` trimmed; ``ValueError`` with a message for the user otherwise."""
    if set(body) != {"contactEmail", "address"} or not all(isinstance(v, str) for v in body.values()):
        raise ValueError("Chỉ sửa được email liên hệ và địa chỉ.")
    email, address = body["contactEmail"].strip(), body["address"].strip()
    if len(email) > MAX_EMAIL or _CONTROL.search(email) or not _EMAIL.fullmatch(email):
        raise ValueError("Email liên hệ không hợp lệ.")
    if not address or len(address) > MAX_ADDRESS or _CONTROL.search(address):
        raise ValueError(f"Địa chỉ cần từ 1 đến {MAX_ADDRESS} ký tự trên một dòng.")
    return {"contactEmail": email, "address": address}
