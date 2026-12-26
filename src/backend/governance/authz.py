"""Deny operations without a matching merchant assignment."""
from .identity import Principal, Role

_ALL = frozenset({'owner', 'manager', 'accountant'})
_FINANCE = frozenset({'owner', 'accountant'})
_PERMISSIONS = {
    'import': frozenset({'importer'}),
    'read': _ALL, 'investigate': _FINANCE, 'dispose': _FINANCE, 'propose': _FINANCE,
    'approve_1': _FINANCE, 'approve_2': _FINANCE, 'handoff': _FINANCE,
    'confirm_knowledge': _FINANCE, 'consent': frozenset({'owner'}),
    'select_strategy': frozenset({'owner'}), 'set_context': frozenset({'owner', 'manager'}),
}


def require(principal: Principal, merchant_id: str, permission: str) -> Role:
    if permission in {'approve_1', 'approve_2', 'handoff', 'consent'} and not principal.explicit:
        raise PermissionError('explicit demo principal header required')
    role = principal.roles.get(merchant_id)
    if not principal.account_id or not principal.name or role not in _PERMISSIONS.get(permission, ()):
        raise PermissionError('permission denied for merchant')
    return role
