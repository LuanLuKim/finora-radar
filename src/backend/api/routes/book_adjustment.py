"""Demo-only application of a signed, record-backed Recovery proposal."""
from ..book_adjustment import adjust
from . import HttpError


def routes(api):
    path = r'/api/merchants/([^/]+)/cases/([^/]+)/book-adjustment'

    def preview(match, query, body, principal):
        return adjust(api, *match, principal)

    def apply(match, query, body, principal):
        if (query or set(body) != {'version', 'release_id'} or type(body['version']) is not int
                or body['version'] < 1 or not isinstance(body['release_id'], str) or not body['release_id']):
            raise HttpError(400, 'invalid adjustment')
        return adjust(api, *match, principal, request=body)

    return [('GET', path, preview), ('POST', path, apply)]
