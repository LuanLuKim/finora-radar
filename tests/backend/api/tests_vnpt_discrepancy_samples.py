"""Public input format to HTTP. No answer file, matching or financial logic here."""
import csv
import io
import json
from base64 import b64encode

from test_vnpt_discrepancy_api import DX, HEADER, IDS, REVIEWER, WHO, post_dx

SOURCES = {'BANG_KE_DOI_TAC': 'PARTNER_STATEMENT', 'SO_HOAN': 'REFUND_LEDGER', 'SAO_KE': 'BANK'}
TYPES = dict(fee='payment_fee', ship='shipping_fee', withhold='withholding', adjust='adjustment',
             cod='cod_pending', notdue='not_due')


def _convert(path, terms):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = csv.DictReader(stream)
        names = next(m for m in terms['cot'].values() if set(m.values()) == set(rows.fieldnames))
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([*HEADER.split(','), 'Mã tham chiếu'])
        for row in rows:
            fields = {k: row[v] for k, v in names.items()}
            kind = terms['loai'][fields['loai']]
            writer.writerow([fields['ma_don'], fields['ma_dong'], TYPES.get(kind, kind), fields['so_tien'],
                             fields['trang_thai'], fields['thoi_gian'], fields['ma_tham_chieu']])
        return output.getvalue().encode()


def _get(site, path):
    code, payload = site('GET', DX + path)
    assert code == 200, payload
    return payload


def replay(site, folder):
    terms = json.loads((folder.parent / 'tu_dien.json').read_text())
    issued, path, actors = {}, None, {}
    accounts = iter((WHO, REVIEWER, 'ACC-KHOA'))

    def actor(name):
        if name not in actors:
            actors[name] = next(accounts)
        return actors[name]

    for step in sorted((folder / 'input').glob('t*'), key=lambda p: int(p.name[1:])):
        manifest = json.loads((step / 'muc_luc.json').read_text())
        skipped, actions = [], []
        for item in manifest:
            kind, file = item['loai_chung_tu'], step / item['tep']
            if kind == 'HO_SO':
                case = json.loads(file.read_text())
                # A resend of the same external version keeps its original balance date.
                as_of = issued.setdefault((case['ma_ho_so'], case['ban']), item['phat_hanh'])
                request = dict(source_system=case['cua_hang'], external_case_id=case['ma_ho_so'],
                               external_version=case['ban'], channel='ERP', currency=case['tien_te'],
                               basis={'truoc_phi': 'gross', 'sau_phi': 'net'}[case['co_so']],
                               expected_amount=case['du_kien'], received_amount=case['thuc_nhan'],
                               order_ids=case['ma_don'], as_of=as_of)
                path = '/' + post_dx(site, request, who=actor(case['nguoi_nhap']))['case_id']
            elif kind in SOURCES:
                raw = file.read_bytes() if kind == 'SAO_KE' else _convert(file, terms)
                request = dict(doc_type=SOURCES[kind], doc_key=item['ma_chung_tu'], file_name=file.name,
                               data=b64encode(raw).decode(), issued_at=item['phat_hanh'])
                post_dx(site, request, path + '/documents', who=actor(item['nguoi_nap']))
            elif kind == 'THAO_TAC':
                actions.extend(json.loads(file.read_text()))
            else:
                skipped.append(file.name)
        prior, decision = None, None
        for action in actions:
            prior = _get(site, path)
            request = dict(decision={'DUYET': 'approve'}[action['viec']], note='Đã đối chiếu',
                           release_id=prior['release_id'], expected_version=prior['version'],
                           version_no=prior['version_no'], request_id=f'review-{next(IDS)}')
            status, decision = site('POST', DX + path + '/decision', request, who=actor(action['nguoi']))
            assert status in (200, 400, 409), decision
        yield dict(step=step.name, file=_get(site, path), skipped=skipped, prior=prior, decision=decision,
                   overview=_get(site, ''), dossier=_get(site, path + '/dossier'))


# Scoring starts here. The adapter above never sees expected.json.
STATUS = dict(OPEN='CON_THIEU', EXPLAINED='DU', SURPLUS='THUA', CONFLICT='MAU_THUAN')
OWNERS = {'Đối tác': 'DOI_TAC', 'Ngân hàng': 'NGAN_HANG', 'Kế toán': 'KE_TOAN',
          'Đơn vị vận chuyển': 'VAN_CHUYEN'}
ALIASES = {v: k for k, v in TYPES.items()}


def observed(step):
    file, dossier = step['file'], step['dossier']
    result, plan = file['result'], dossier['plan']
    values = dict(da_giai_thich=result['explained_vnd'], trang_thai=STATUS[result['status']],
                  so_ho_so=step['overview']['case_count'], bo_can_cu=dossier['removed_line_ids'],
                  dung=plan['stop'])
    rows = result['by_cause'] + result['payments']
    if all(r.get('line_type') and r.get('line_ids') for r in rows):
        values['khoan'] = [dict(loai=ALIASES.get(r['line_type'], r['line_type']), don=r['order_id'],
                                so_tien=r['amount_vnd'], ma_dong=r['line_ids']) for r in rows]
    if 'question' in plan:
        question = plan['question']
        values['hoi'] = None
        if question is not None:
            values['hoi'] = dict(ai=OWNERS[question['owner']], so_tien=question['amount_vnd'])
            if 'until' in question:
                values['hoi']['cho_den'] = question['until']
    if len(result['conflict_details']) == 1:
        records = result['conflict_details'][0]['records']
        values['mau_thuan'] = dict(ma_dong=[r['line_id'] for r in records],
                                   so_tien=[r['amount_vnd'] for r in records])
    if step['decision'] and step['decision'].get('error') == 'independent_reviewer_required':
        values['duyet'] = 'BI_CHAN'
    elif file['status'] in ('APPROVED', 'REOPENED'):
        values['duyet'] = {'APPROVED': 'DA_DUYET', 'REOPENED': 'MO_LAI'}[file['status']]
    elif step['decision'] is None:
        values['duyet'] = 'CHUA'
    # Compare the exact version returned by GET before and after the action, including its evidence.
    if step['prior'] and step['prior']['versions']:
        values['ban_cu_con'] = step['prior']['versions'][-1] in file['versions']
    return values


def _canonical(field, value):
    if field == 'khoan':
        return sorted((r['loai'], r['don'], r['so_tien'], sorted(r['ma_dong'])) for r in value)
    if field == 'mau_thuan' and value:
        return sorted(zip(value['ma_dong'], value['so_tien'], strict=True))
    if field == 'bo_can_cu':
        return sorted(value)
    if field == 'hoi' and value is not None:
        return {k: v for k, v in value.items() if k != 've'}
    return value


def compare(field, values, expected):
    actual = values.get(field, 'chưa có')
    missing = field not in values
    if field == 'hoi' and isinstance(expected, dict) and isinstance(actual, dict):
        missing = bool((expected.keys() - {'ve'}) - actual.keys())
        if 'cho_den' not in expected:
            actual = {k: v for k, v in actual.items() if k != 'cho_den'}
    verdict = 'chưa có' if missing else 'đạt' if (
        type(actual) is type(expected) and _canonical(field, actual) == _canonical(field, expected)) else 'sai'
    return dict(ket_qua=verdict, thuc_te=actual, dap_an=expected)


def grade(steps, expected):
    report = dict(ma=expected['ma'], moc={}, tep_chua_ho_tro={})
    for step in steps:
        name = step['step']
        external = step['file']['case']['external_case_id']
        assert set(expected['moc'][name]) == {external}
        target = expected['moc'][name][external]
        fields = {'trang_thai', *expected['cham']}
        fields.add('mau_thuan' if target['trang_thai'] == 'MAU_THUAN' else 'da_giai_thich')
        values = observed(step)
        report['moc'][name] = {k: compare(k, values, target[k]) for k in sorted(fields)}
        report['tep_chua_ho_tro'][name] = step['skipped']
    report['dat'] = (report['moc'].keys() == expected['moc'].keys()
                     and all(v['ket_qua'] == 'đạt' for m in report['moc'].values() for v in m.values()))
    return report
