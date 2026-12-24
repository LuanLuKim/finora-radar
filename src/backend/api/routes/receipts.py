"""Merchant-scoped supplemental refund receipts."""
from ..receipts import process_receipts


def routes(api):
    def handle(match, query, body, principal):
        mid, operation = match
        return process_receipts(api, mid, principal, body, apply=operation == 'apply')

    handle.snapshot_read = True  # The service rechecks the source and locks only the commit.
    return [('POST', r'/api/merchants/([^/]+)/receipts/(preview|apply)', handle)]
