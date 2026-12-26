"""The sender must expose receiver failures, even when a request was acknowledged."""
import csv
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
from tests_vnpt import MID
from tests_vnpt_site import WHO
from test_vnpt_source_import import session  # noqa: F401


def sample(folder, fee, refund):
    folder.mkdir()
    (folder / 'tu_dien.json').write_text(json.dumps(dict(
        cot={'gateway': dict(ma_don='order', ma_dong='id', loai='type', so_tien='money',
                             trang_thai='state', thoi_gian='date', ma_tham_chieu='ref')},
        loai={'processing': 'fee', 'return': 'refund'}, trang_thai={'done': 'ok', 'cancel': 'huy'})))
    for i in range(2):
        d = folder / 'example' / 'input' / f't{i}'
        d.mkdir(parents=True)
        issued = f'2026-12-{25+i}T09:00:00+07:00'
        index = []
        if not i:
            (d / 'ho_so.json').write_text(json.dumps(dict(
                ma_ho_so='ERP-R', ban=1, co_so='truoc_phi', tien_te='VND',
                du_kien=1000000, thuc_nhan=650000, ma_don=['XYZ'])))
            index.append(dict(tep='ho_so.json', loai_chung_tu='HO_SO', ma_chung_tu='ERP-R', phat_hanh=issued))
        data = io.StringIO()
        w = csv.writer(data)
        w.writerow(['order', 'id', 'type', 'money', 'state', 'date', 'ref'])
        for key, kind, amt, status in [('F','processing',fee,'done'), ('R','return',refund,'cancel' if i else 'done')]:
            w.writerow(['XYZ', key, kind, -amt, status, '25/12/2026 08:00:00', key])
        (d / 'items.csv').write_text(data.getvalue())
        index.append(dict(tep='items.csv',loai_chung_tu='BANG_KE_DOI_TAC', ma_chung_tu='PS',phat_hanh=issued))
        (d / 'muc_luc.json').write_text(json.dumps(index))
    return folder / 'example'


def send(session, folder, fault):
    proc = subprocess.run([sys.executable, '-B', '-m', 'scripts.vnpt.mock_accounting',
                           str(folder), str(session.server.server_port), MID, WHO, '--channel', 'QR', '--fault', fault],
                          capture_output=True, text=True, timeout=40)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@pytest.mark.parametrize('fault', ['gui_trung','mat_mang','sua_so','gui_ban_cu'])
def test_sender(session, tmp_path, fault):
    report = send(session, sample(tmp_path/'samples',200000,100000), fault)
    track = report['track']
    assert {s['cases'] for s in track} == {1}
    assert all(s['decisions'] == 0 for s in track)
    assert {s['issued_at'] for s in track if s['kind']=='PARTNER_STATEMENT'} == {
        '2026-12-25T09:00:00+07:00', '2026-12-26T09:00:00+07:00'}
    assert track[0]['open']==350000
    assert track[-1]['documents'] >= 2
    assert any(s['open']==50000 and s['version']==1 for s in track)
    assert any(s['open']==150000 and s['version']==2 for s in track)
    assert len({s['request_id'] for s in track}) >= 4
    if fault=='gui_ban_cu':
        # Verify the probe, regardless of the receiver's implementation. A separate gate judges the replay.
        assert track[-1]['issued_at'] < track[-2]['issued_at']
        assert track[-2]['open']==150000
        print(json.dumps(report))
    else:
        assert track[-1]['open']==150000 and track[-1]['version']==2
        if fault=='sua_so':
            assert 409 in {s['status'] for s in track}
        if fault=='mat_mang':
            assert any(s['status'] is None for s in track)



def test_same_code_another_sender(session, tmp_path):
    from tests_vnpt_site import BASE
    from test_vnpt_discrepancy_api import CASE
    head = session.request('overview', path=BASE+'/')
    other = session.request('discrepancies', dict(CASE, source_system='another', external_case_id='ERP-R',
                            request_id='another-1', expected_version=head['version'], release_id=head['release_id']),
                            path=BASE+'/')
    send(session, sample(tmp_path/'samples', 180000, 90000), 'mat_mang')
    assert not session.request('discrepancies/'+other['case_id'],path=BASE+'/')['documents']
