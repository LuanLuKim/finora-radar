"""A running Radar API on a temporary store."""
import json
import threading
import urllib.error
import urllib.request

import pytest
from tests_vnpt import AS_OF, MID

from backend.api.server import FinoraApi, serve
from database.store import Store
from scripts.vnpt.build import build

BASE = f'/api/merchants/{MID}/assurance'
WHO = 'ACC-LEHA'
CONFIRMED = dict(partner_id='P01', rail='VIETQR', prefix='QR-', effective_from='2026-10-01')


def open_api(folder, monkeypatch, flag='1', name='a', stores=((MID, 'owner'),)):
    if flag is None:
        monkeypatch.delenv('FINORA_VNPT', raising=False)
    else:
        monkeypatch.setenv('FINORA_VNPT', flag)
    monkeypatch.setenv('FINORA_AI_MODE', 'off')
    monkeypatch.setenv('FINORA_VNPT_OCR', 'fixture')
    package = folder / 'vnpt/seed-44/demo/package'
    if not package.exists():
        build(44, 'demo', folder)
    db = Store(folder / f'{name}.sqlite')
    api = FinoraApi(db, package, AS_OF.isoformat(), account_stores=stores)
    api.seed_identities()
    api.sync()
    web = serve(api, 0, quiet=True)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    return api, web, db


@pytest.fixture
def site(tmp_path, monkeypatch):
    api, web, db = open_api(tmp_path, monkeypatch)
    url = f'http://127.0.0.1:{web.server_address[1]}'

    def call(method, path, body=None, who=WHO):
        headers = {'Content-Type': 'application/json', **({'X-Finora-Principal': who} if who else {})}
        request = urllib.request.Request(url + path, method=method, headers=headers,
                                         data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())
    call.api = api
    yield call
    web.shutdown()
    web.server_close()
    db.close()


def head(site, request, **extra):
    status, body = site('GET', BASE + '/overview')
    assert status == 200
    return dict(release_id=body['release_id'], expected_version=body['version'], request_id=request, **extra)
