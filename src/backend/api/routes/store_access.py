"""Demo owner controls for assigning existing accountants to individual stores."""
import re

from ..account import ACCOUNT_ID, DEMO_ACCOUNTANTS
from . import HttpError


def routes(api):
    if not getattr(api, 'demo', False):
        return []

    def matrix(principal, query, change=None):
        if (not principal or not principal.explicit or principal.account_id != ACCOUNT_ID
                or 'owner' not in principal.roles.values()):
            raise PermissionError('explicit owner required')
        if query:
            raise HttpError(400, 'invalid_input')
        if change is not None:
            if (set(change) != {'account_id', 'store_id', 'granted', 'expected_version'}
                    or type(change['granted']) is not bool or type(change['expected_version']) is not int
                    or change['expected_version'] < 0
                    or any(not isinstance(change[k], str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', change[k])
                           for k in ('account_id', 'store_id'))):
                raise HttpError(400, 'invalid_input')
            if change['account_id'] not in DEMO_ACCOUNTANTS or principal.roles.get(change['store_id']) != 'owner':
                raise PermissionError('assignment outside demo owner scope')

        names = {s['id']: s['name'] for s in api.merchants(principal)['merchants']
                 if principal.roles.get(s['id']) == 'owner'}
        if not names or (change is not None and change['store_id'] not in names):
            raise PermissionError('store unavailable')
        snapshot = api.db.store_access(principal.account_id, DEMO_ACCOUNTANTS, change)
        owned = [mid for mid in snapshot['store_ids'] if mid in names]
        return {'version': snapshot['version'], 'stores': [{'id': mid, 'name': names[mid]} for mid in owned],
                'accountants': [{'account_id': a['account_id'], 'name': a['name'],
                                 'store_ids': [mid for mid in owned if mid in a['store_ids']]}
                                for a in snapshot['accountants'] if a['account_id'] in DEMO_ACCOUNTANTS]}

    return [('GET', '/api/account/store-access', lambda m, q, b, principal: matrix(principal, q)),
            ('POST', '/api/account/store-access', lambda m, q, b, principal: matrix(principal, q, b))]
