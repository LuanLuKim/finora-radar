"""Exercise the real importer without the optional BTC package."""
from scripts.vnpt.test_ports import ports
from base64 import b64encode
from io import BytesIO
import json

import pytest
from openpyxl import Workbook
from tests_vnpt import AS_OF, MID
import tests_vnpt_site
from tests_vnpt_site import WHO
from http.client import HTTPConnection

PATH = f'/api/merchants/{MID}/source-import/'
HEADER = 'Mã dòng sao kê;Mã cửa hàng;Ngày hạch toán;Số tiền;Mã tham chiếu\n'
ROW = f'B1;{MID};02/12/2026;60.000;A10\n'
SAMPLE = HEADER + ROW
ORDER = ('order_id;merchant_id;channel_code;order_time;fulfillment_status;currency;gmv_vnd;'
         'seller_basis_vnd;customer_payable_vnd\n'
         f'O11;{MID};POS;2026-11-21T10:00;cancelled;VND;63000;63000;63000\n')


def item(raw, **extra):
    return dict(data=b64encode(raw.encode() if isinstance(raw, str) else raw).decode(), **extra)


class Session:
    def __init__(self, folder, monkeypatch):
        self.args = folder, monkeypatch
        self.api, self.server, self.db = tests_vnpt_site.open_api(*self.args)
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()

    def restart(self):
        self.close()
        self.__init__(*self.args)

    def request(self, op, body=None, actor=WHO, status=200, path=PATH):
        conn = HTTPConnection('127.0.0.1', self.server.server_port, timeout=20)
        headers = {'Content-Type': 'application/json'}
        if actor:
            headers['X-Finora-Principal'] = actor
        try:
            conn.request('GET' if body is None else 'POST', path + op,
                         None if body is None else json.dumps(body), headers)
            response = conn.getresponse()
            code, value = response.status, json.load(response)
        finally:
            conn.close()
        assert code == status, value
        return value

    @property
    def head(self):
        return self.db.active_release(MID)

    @property
    def snapshot(self):
        return self.api.binding(MID)[0].snapshot

    def mapped(self, source, data, **options):
        file = item(data, source=source, **options)
        result = self.request('inspect', dict(file=file))
        assert not result.get('errors'), result
        return dict(file, mapping=result['mapping'])

    def stage(self, *files, cutoff=AS_OF.date().isoformat()):
        head = self.head
        body = dict(files=files, cutoff=cutoff, release_id=head['release_id'])
        result = self.request('preview', body)
        assert self.head == head
        return result, dict(body, confirm=True, preview_id=result.get('preview_id'))

    def bank(self, data=SAMPLE, cutoff=AS_OF.date().isoformat(), **options):
        return self.stage(self.mapped('bank_statement', data, **options), cutoff=cutoff)

    def apply(self, staged):
        result, command = staged
        assert result['can_apply'], result
        applied = self.request('apply', command)
        assert applied['applied'] and self.head['release_id'] == applied['release_id']
        return applied


@pytest.fixture
def session(tmp_path, monkeypatch):
    serve = tests_vnpt_site.serve

    def local(api, port, **kwargs):
        for candidate in ports(18000, 18050):
            try:
                return serve(api, candidate, **kwargs)
            except OSError as exc:
                if exc.errno != 98:  # address in use on Linux
                    raise
        raise RuntimeError('No import test ports available')

    monkeypatch.setattr(tests_vnpt_site, 'serve', local)
    client = Session(tmp_path, monkeypatch)
    try:
        yield client
    finally:
        client.close()


def test_confirm_named_actor_token_shop_release_retry_and_restart(session):
    s = session
    before = s.head
    preview, command = s.bank()
    assert preview['summary'][0]['counts'] == {'add': 1}
    for changes in (dict(confirm=False), dict(release_id='old'), dict(preview_id='wrong')):
        s.request('apply', {**command, **changes}, status=409)
    s.request('apply', command, actor='ACC-MAI', status=409)
    s.request('apply', command, actor=None, status=401)
    s.request('apply', command, path=PATH.replace(MID, 'MCH-952'), status=403)
    assert s.head == before
    s.apply((preview, command))
    assert s.request('apply', command)['duplicate']
    s.restart()
    assert s.head['snapshot_version'] == before['snapshot_version'] + 1
    assert next(r for r in s.snapshot.records('bank_statement') if r.key == 'B1').get('amount_vnd') == 60000
    assert s.request('inspect', dict(file=item(SAMPLE, source='bank_statement')))['saved']
    receipt, = s.db.list_artifacts(MID, 'Z1', 'source_bundle')
    assert receipt['payload']['actor'] == WHO
    assert json.loads(receipt['payload']['bundle'])['files'] == list(command['files'])


def test_bad_rows_and_explicit_correction(session):
    s = session
    for data in (SAMPLE.replace(MID, 'MCH-952'), SAMPLE.replace('02/12', '03/12'),
                 SAMPLE.replace('60.000', '60.5'), SAMPLE + ROW.replace('60.000', '61000')):
        assert s.bank(data)[0]['errors']
    assert s.stage(s.mapped('sales_orders', ORDER.replace('VND', 'USD')))[0]['errors']
    s.apply(s.bank(SAMPLE + ROW))
    corrected = SAMPLE.replace('60.000', '61000')
    assert s.bank(corrected)[0]['errors']
    stage = s.bank(corrected, correction=True)
    assert stage[0]['summary'][0]['changes'][0]['amounts']['amount_vnd'] == ['60000', '61000']
    s.apply(stage)


def test_multisheet_formula_rejected_without_publishing(session):
    book = Workbook()
    book.active.append(['Hướng dẫn'])
    data = book.create_sheet('Chi tiết')
    for row in SAMPLE.splitlines():
        data.append(row.split(';'))

    def export():
        stream = BytesIO()
        book.save(stream)
        return stream.getvalue()

    before = session.head
    result, _ = session.bank(export(), cutoff='2026-12-03', sheet=data.title)
    assert result['can_apply'] and 'payments' in result['incomplete']
    data['D2'] = '=1+1'
    bad = item(export(), source='bank_statement', sheet=data.title)
    assert session.request('inspect', dict(file=bad))['errors']
    assert session.head == before


def test_header_only_requires_explicit_quiet_period(session):
    s = session
    s.apply(s.bank(cutoff='2026-12-03'))
    s.apply(s.bank(cutoff='2026-12-03', complete=True))
    assert s.bank(HEADER, '2026-12-04', complete=True)[0]['errors']
    s.apply(s.bank(HEADER, '2026-12-04', complete=True, empty_period=True))
    assert s.snapshot.coverage['bank_statement'].usable_window.end.isoformat() == '2026-12-04'


def test_bank_sides_and_ambiguous_shop(session):
    header = 'Mã dòng sao kê;Mã cửa hàng;Ngày giao dịch;Ghi có;Ghi nợ\n'
    rows = f'IN;{MID};01/12/2026;45.000;0\nOUT;{MID};02/12/2026;;10.000\n'
    session.apply(session.bank(header + rows))
    amounts = {r.key: r.get('amount_vnd') for r in session.snapshot.records('bank_statement')}
    assert (amounts['IN'], amounts['OUT']) == (45000, -10000)
    for bad in ['100;200', '0;0', '-10;0', ';', ';abc']:
        assert session.bank(header + f'X;{MID};01/12/2026;' + bad)[0]['errors']
    bad = SAMPLE.replace('Mã cửa hàng', 'merchant_id;Mã shop').replace(MID, MID + ';MCH-952')
    file = item(bad, source='bank_statement')
    assert session.request('inspect', dict(file=file))['errors']
    assert session.stage(dict(file, bind_shop=True, mapping={}))[0]['errors']


def test_auto_supplement_separate_capabilities_and_version(session):
    s = session
    base = dict(file=item(SAMPLE), auto=True)
    s.request('inspect', base, actor=None, status=401)
    s.db.put_account('READ', dict(name='Read', email='', merchants=[dict(merchant_id=MID, access='manager')]))
    s.request('inspect', base, actor='READ', status=403)
    info = s.request('inspect', base)
    assert info['source'] == 'bank_statement'
    body = dict(base, release_id=info['release_id'])
    auto = s.request('preview', body)
    command = dict(body, preview_id=auto['preview_id'])
    manual_file = dict(base['file'], **{k: info[k] for k in ('source', 'mapping', 'sheet')})
    _, manual = s.stage(manual_file)
    s.request('apply', dict(manual, preview_id=auto['preview_id']), status=409)
    for change in (dict(preview_id=manual['preview_id']), dict(release_id='old'),
                   dict(file=item(SAMPLE.replace('60.000', '61000')))):
        s.request('apply', {**command, **change}, status=409)
    s.request('apply', command, actor='ACC-MAI', status=409)
    assert s.request('apply', dict(command, files=[manual_file]))['errors']
    assert s.request('apply', command)['applied']
    s.request('apply', command, status=409)
    current = dict(body, release_id=s.head['release_id'])
    assert s.request('preview', current)['duplicate']
    update = dict(current, file=item(SAMPLE.replace('60.000', '61000')))
    rejected = s.request('preview', update)
    assert rejected['errors'] and not rejected['can_apply'] and 'preview_id' not in rejected
