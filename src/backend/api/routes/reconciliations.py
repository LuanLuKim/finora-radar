"""Read-only v1 snapshots. Publication is never controlled by the HTTP request."""
import os
from backend.governance.authz import require
from backend.common.canonical import digest
from . import HttpError


def routes(api):
    def read(match, query, body, principal):
        mid, *parts = match
        if not principal or not principal.explicit:
            raise PermissionError('Named principal required')
        require(principal,mid,'investigate')
        if not parts:
            packets = api.db.list_artifacts(mid,'Z3','Reconciliation')
            return dict(items=[dict(id=digest(x['payload']['key']),key=x['payload']['key'],
                                    revision=x['payload']['revision']) for x in packets])
        version=int(parts[1]) if len(parts)>1 else None
        found=api.db.get_artifact(mid,'Z3','Reconciliation',parts[0],version)
        if not found:
            raise HttpError(404,'Unknown reconciliation')
        return found['payload']

    read.snapshot_read=True
    path=r'/api/merchants/([^/]+)/reconciliations'
    detail=path+r'/([a-f0-9]{64})'
    def run(match, query, body, principal):
        mid, = match
        require(principal, mid, 'propose')
        if not principal.explicit:
            raise PermissionError('Named principal required')
        cycle = getattr(api, 'cycle', None)
        if not cycle or mid not in cycle.shops:
            raise HttpError(404, 'No schedule')
        if body.keys() != {'run'} or body['run'] is not True:
            raise HttpError(400, 'Only early execution is allowed')
        try:
            return cycle.run(mid, early=True)
        except (ValueError, KeyError, OSError) as exc:
            raise HttpError(503, 'Reconciliation deferred') from exc

    extra = [('POST',path+'/run',run)] if os.getenv('FINORA_VNPT')=='1' else []
    return extra + [('GET',path,read),('GET',detail,read),('GET',detail+r'/([1-9][0-9]{0,17})',read)]
