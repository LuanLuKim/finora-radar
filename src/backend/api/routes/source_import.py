"""Explicitly authorized inspection, preview and confirmation for source files."""
from backend.data_integration.merchant_files import SOURCES, schema
from backend.governance.authz import require
from ..source_import import automatic_import, inspect_file, publish_files
from . import HttpError


def routes(api):
    def handle(match, query, body, principal):
        mid, operation = match
        if not principal or not principal.explicit:
            raise PermissionError('named principal required')
        require(principal,mid,'investigate')
        try:
            if operation == 'catalog':
                return dict(merchant_id=mid, sources=[dict(key=k,name=name,fields=schema(k))
                                                     for k,name in SOURCES.items()])
            if 'auto' in body:
                return automatic_import(api, mid, principal, body, operation)
            if operation == 'inspect':
                return dict(merchant_id=mid, **inspect_file(api,mid,body))
            return publish_files(api,mid,principal,body,operation=='apply')
        except ValueError as exc:
            message = str(exc)
            if not message or not message[0].isupper() or len(message)>190:
                message = 'Không đọc được tệp hoặc ngày chốt. Kiểm tra lại định dạng.'
            return dict(merchant_id=mid,can_apply=False,errors=[dict(message=message)])
        except (TypeError,KeyError,OverflowError) as exc:
            raise HttpError(400,'invalid import') from exc

    handle.snapshot_read = True
    path = r'/api/merchants/([^/]+)/source-import/'
    return [('GET',path+'(catalog)',handle), ('POST',path+'(inspect|preview|apply)',handle)]
