"""Resolve demo identities from DB-backed merchant memberships."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Protocol

PRINCIPAL_HEADER = 'X-Finora-Principal'
Role = Literal['owner', 'manager', 'accountant', 'importer']


class AccountReader(Protocol):
    def get_account(self, account_id: str) -> dict | None: ...


@dataclass(frozen=True)
class Principal:
    account_id: str
    name: str
    roles: Mapping[str, Role]
    explicit: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, 'roles', MappingProxyType(dict(self.roles)))

    def to_dict(self) -> dict:
        return dict(account_id=self.account_id, name=self.name, roles=dict(self.roles))


def resolve_principal(db: AccountReader, account_id: str | None) -> Principal:
    if not account_id or not account_id.isascii() or not all(
            character.isalnum() or character in '-_.' for character in account_id):
        raise PermissionError('unknown principal')
    record = db.get_account(account_id)
    if record is None or not record.get('name') or record.get('account_id') != account_id:
        raise PermissionError('unknown principal')
    roles = {member['merchant_id']: member['access'] for member in record['merchants']
             if member['access'] in ('owner', 'manager', 'accountant', 'importer')}
    return Principal(account_id, record['name'], roles)
