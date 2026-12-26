from contextlib import contextmanager
from scripts.vnpt.test_ports import ports
from datetime import timedelta
from threading import Thread
import json
from http.client import HTTPConnection

from scripts.vnpt.channel_world import package, csv_file, export_files
from backend.api.server import FinoraApi, serve
from database.store import Store
from tests_vnpt_site import WHO


@contextmanager
def site(folder, world, name, *, web=False):
    root = folder/'package'
    if not root.exists():
        package(world,root)
    db = Store(folder/f'{name}.sqlite')
    server = None
    try:
        api = FinoraApi(db,root,(world.start-timedelta(seconds=1)).isoformat(),
                        account_stores=tuple((mid,'owner') for mid in world.shops))
        api.seed_identities()
        api.sync()
        if web:
            for p in ports(18200,18300):
                try:
                    server = serve(api,p,quiet=True)
                    break
                except OSError as exc:
                    if exc.errno!=98:
                        raise
            assert server
            Thread(target=server.serve_forever,daemon=True).start()
        def call(path, body=None, actor=WHO):
            conn = HTTPConnection('127.0.0.1',server.server_port,timeout=60)
            try:
                conn.request('POST' if body else 'GET',path,json.dumps(body) if body else None,
                             {'Content-Type':'application/json','X-Finora-Principal':actor})
                resp = conn.getresponse()
                return resp.status, json.load(resp)
            finally:
                conn.close()
        yield api,call
    finally:
        if server:
            server.shutdown()
            server.server_close()
        db.close()


def manual(api, call, world, mid, at):
    data = export_files(world,at)[mid]
    files = [dict(csv_file(s,rows), complete=True) for s,rows in data.items() if rows]
    path = f'/api/merchants/{mid}/source-import/'
    body = dict(cutoff=str(at.date()), files=files, release_id=api.binding(mid)[1].release_id)
    code, preview = call(path+'preview',body)
    assert code==200 and not preview.get('errors'), preview.get('errors')
    if preview['duplicate']:
        return preview
    code, result = call(path+'apply',dict(body,confirm=True,preview_id=preview['preview_id']))
    assert code==200 and result['applied'],result.get('errors')
    return result
