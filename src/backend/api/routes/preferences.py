"""Authenticated per-account settings. An account cannot supply somebody else's ID."""
from backend.knowledge.preferences import change_preferences, preferences
from backend.shared_state.zones import ZoneStore

from . import HttpError


def routes(api):
    store = ZoneStore(api.db)
    path = r'/api/merchants/([^/]+)/work-preferences'

    def read(match, query, body, principal):
        if not principal or not principal.explicit:
            raise PermissionError('select an account first')
        return preferences(store, match[0], principal)

    def save(match, query, body, principal):
        if not principal:
            raise PermissionError('a named principal is required')
        try:
            return change_preferences(store, match[0], principal, body)
        except ValueError as exc:
            raise HttpError(400, str(exc)) from exc

    return [('GET', path, read), ('POST', path, save)]
