"""Loopback ERP sender. Temporary named test identity. Only read input stages and public field names."""
import argparse
import base64
import csv
import io
import json
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

DOCUMENT = dict(BANG_KE_DOI_TAC='PARTNER_STATEMENT', SO_HOAN='REFUND_LEDGER', SAO_KE='BANK')
TYPES = dict(fee='payment_fee', ship='shipping_fee', adjust='adjustment', withhold='withholding',
             cod='cod_pending', notdue='not_due', subsidy='platform_subsidy')


def statement(path, dictionary):
    stream = io.StringIO()
    output = csv.writer(stream)
    output.writerow(['order_id','line_id','line_type','amount_vnd','status','at','reference'])
    with path.open(encoding='utf-8-sig', newline='') as f:
        rows = csv.DictReader(f)
        fields = next(m for m in dictionary['cot'].values() if set(m.values()) <= set(rows.fieldnames))
        for row in rows:
            data = {k: row[v] for k,v in fields.items()}
            kind = dictionary['loai'].get(data['loai'], data['loai'])
            status = dictionary['trang_thai'].get(data['trang_thai'])
            output.writerow([data['ma_don'], data['ma_dong'], TYPES.get(kind, kind), data['so_tien'],
                             dict(ok='completed', huy='cancelled', cho='pending', tuchoi='rejected').get(
                                 status, data['trang_thai']), data['thoi_gian'], data['ma_tham_chieu']])
    return stream.getvalue().encode()


def inputs(case, channel, unsupported):
    dictionary = json.loads((case.parent / 'tu_dien.json').read_text())
    stages = sorted((case/'input').glob('t[0-9]*'), key=lambda p: int(p.name[1:]))
    if not stages:
        raise ValueError('Chưa có mốc đầu vào')
    for stage in stages:
        for meta in json.loads((stage/'muc_luc.json').read_text()):
            kind = meta['loai_chung_tu']
            path = stage / meta['tep']
            if path.resolve().parent != stage.resolve():
                raise ValueError('Tệp ngoài mốc nhập')
            issued = meta['phat_hanh']
            if kind == 'HO_SO':
                data = json.loads(path.read_text())
                yield kind, dict(source_system='ERP', channel=channel, currency=data['tien_te'],
                                 external_case_id=data['ma_ho_so'], external_version=data['ban'],
                                 basis={'truoc_phi':'gross','sau_phi':'net'}[data['co_so']],
                                 expected_amount=data['du_kien'], received_amount=data['thuc_nhan'],
                                 order_ids=data['ma_don'], as_of=issued)
            elif kind in DOCUMENT:
                raw = path.read_bytes() if kind == 'SAO_KE' else statement(path, dictionary)
                yield DOCUMENT[kind], dict(doc_type=DOCUMENT[kind], doc_key=meta['ma_chung_tu'],
                                           issued_at=issued, file_name=path.name, data=base64.b64encode(raw).decode())
            else:
                unsupported.append(dict(stage=stage.name, kind=kind, reason='Chưa có đường nhập 12.1'))


def run(case, port, merchant, actor, channel, fault):
    base = '/api/merchants/' + quote(merchant, safe='') + '/assurance'
    route = '/discrepancies'
    track, unsupported, history = [], [], {}
    cid = None

    def request(path, body=None, disconnect=False):
        conn = HTTPConnection('127.0.0.1', port, timeout=15)
        try:
            conn.request('GET' if body is None else 'POST', base + path,
                         json.dumps(body) if body else None,
                         {'Content-Type':'application/json','X-Finora-Principal':actor})
            response = conn.getresponse()
            if disconnect:  # commit completed, discard response before reading any result
                return None, None
            return response.status, json.load(response)
        finally:
            conn.close()

    def send(kind, payload, lose=False, retry=None):
        nonlocal cid
        head = request('/overview')[1]
        body = retry or dict(payload, request_id=str(uuid4()), release_id=head['release_id'],
                             expected_version=head['version'])
        target = route if kind == 'HO_SO' else f'{route}/{cid}/documents'
        code, result = request(target, body, lose)
        if code not in (None, 200, 409):
            raise ValueError((code, result.get('message')))
        cases = request(route)[1]['cases']
        if not cid:
            matches = [c['case_id'] for c in cases if all(c['case'][k] == payload[k]
                       for k in ('source_system', 'external_case_id'))]
            if len(matches) != 1 or (code == 200 and result['case_id'] != matches[0]):
                raise ValueError('Không xác định duy nhất hồ sơ đã ghi')
            cid = matches[0]
        current = request(route+'/'+cid)[1]
        track.append(dict(kind=kind, request_id=body['request_id'], status=code, issued_at=payload.get('issued_at'),
                          cases=len(cases), documents=len(current['documents']), decisions=len(current['decisions']),
                          version=current['version_no'], open=current['result']['unexplained_vnd']))
        return body

    for kind, payload in inputs(case, channel, unsupported):
        if not cid and kind != 'HO_SO':
            raise ValueError('Thiếu hồ sơ trước chứng từ')
        body = send(kind, payload, lose=fault=='mat_mang')
        if fault in ('gui_trung','mat_mang'):
            send(kind, payload, retry=body)
            send(kind, payload)
        elif fault=='sua_so' and kind=='HO_SO':
            send(kind, dict(payload, received_amount=payload['received_amount']+1))
        elif fault=='gui_ban_cu' and kind!='HO_SO':
            key = payload['doc_key']
            if key in history:
                send(kind, payload)
                send(kind, history[key])
            history[key] = payload
    return dict(track=track, unsupported=unsupported)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('case', type=Path)
    parser.add_argument('port', type=int)
    parser.add_argument('merchant')
    parser.add_argument('actor')
    parser.add_argument('--channel', required=True)
    parser.add_argument('--fault', choices=['gui_trung','gui_ban_cu','mat_mang','sua_so'])
    try:
        print(json.dumps(run(**vars(parser.parse_args()))))
    except (StopIteration, KeyError, OSError, ValueError) as exc:
        parser.error(f'Chưa đủ dữ liệu hoặc lỗi nhập: {exc}')
