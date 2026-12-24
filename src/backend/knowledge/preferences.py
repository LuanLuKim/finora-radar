"""Personal display choices for one merchant. Never used for policy or approval."""
from backend.governance.authz import require


def preferences(store, mid, principal):
    role = require(principal, mid, 'read')
    entry = store.get_entry('Z11', 'work_preferences', mid, principal.account_id)
    fields = {'alert_vnd': None} if role == 'owner' else {'reading': 'standard'}
    values = (entry or {}).get('payload', {})
    return dict(merchant_id=mid, account_id=principal.account_id, role=role,
                version=entry['version'] if entry else 0,
                **{name: values.get(name, default) for name, default in fields.items()})


def change_preferences(store, mid, principal, body):
    role = require(principal, mid, 'investigate')
    if not principal.explicit:
        raise PermissionError('select an account first')
    field = 'alert_vnd' if role == 'owner' else 'reading'
    version, value = body.get('version'), body.get(field)
    if set(body) != {field, 'version'} or type(version) is not int or version < 0:
        raise ValueError('invalid preference or version')
    if role == 'owner':
        if value is not None and (type(value) is not int or not 0 < value <= 10**15):
            raise ValueError('enter a positive amount in VND or null')
    elif value not in ('standard', 'guided', 'proof'):
        raise ValueError('unknown reading mode')
    store.put('Z11', 'work_preferences', mid, principal.account_id, {field: value},
              'knowledge', expected_version=version)
    return preferences(store, mid, principal)
