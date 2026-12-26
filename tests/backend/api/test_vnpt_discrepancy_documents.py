from base64 import b64encode
from io import BytesIO

from openpyxl import Workbook
from test_vnpt_discrepancy_api import AT, DX, FEE, HEADER, REFUND, SCOPED, doc, post_dx
from tests_vnpt_site import site  # noqa: F401


def test_cross_check_and_revision_history(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    for key in ('one', 'two'):
        out = post_dx(site, doc(FEE, key=key, name=key + '.csv'), path + '/documents')
        assert out['result']['explained_vnd'] == 200000
    assert len(out['result']['by_cause'][0]['event_ids']) == 2
    version = out['version_no']
    again = post_dx(site, doc(FEE, key='two', name='new.csv'), path + '/documents')
    assert again['version_no'] == version
    clash = post_dx(site, doc(FEE.replace('200.000', '201.000'), key='two'), path + '/documents')
    assert clash['status'] == 'CONFLICT' and clash['result']['explained_vnd'] == 0
    again = post_dx(site, doc(key='two'), path + '/documents')
    assert again['result']['explained_vnd'] == 200000
    documents = site('GET', DX + path)[1]['documents']
    assert len(documents) == 5 and documents[-1]['version_no'] == 4
    assert documents[0]['doc_type'] == 'PARTNER_STATEMENT' and documents[0]['data'] == doc(FEE)['data']


def test_cannot_choose_source_amount_or_event_id(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    for extra in [dict(source='ENGINE'), dict(amount_vnd=350000), dict(event_id='fake'), dict(doc_type='ENGINE')]:
        post_dx(site, dict(doc(FEE), **extra), path + '/documents', 400)
    post_dx(site, dict(events=[dict(kind='dispute', refers='missing')]), path + '/events', 400)
    out = post_dx(site, doc(FEE), path + '/documents')
    dispute = dict(kind='dispute', refers=out['result']['active'][0])
    for extra in [dict(source='ENGINE'), dict(amount_vnd=0), dict(event_id='fake'), dict(kind='withdraw')]:
        post_dx(site, dict(events=[dict(dispute, **extra)]), path + '/events', 400)
    result = post_dx(site, dict(events=[dispute]), path + '/events')['result']
    assert result['disputed'] and result['explained_vnd'] == 200000


def test_unusable_lines_and_customer_letter(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    out = post_dx(site, doc(REFUND.replace('O1', 'O2'), FEE.replace(',F,', ',,'),
                            FEE.replace('payment_fee', 'other'), FEE.replace('Hoàn tất', 'Đang chờ'),
                            f'O1,V,voucher,10000,completed,{AT}'), path + '/documents')
    assert len(out['open_leads']) == 4 and out['result']['explained_vnd'] == -10000
    letter = dict(doc(key='letter', kind='CUSTOMER'), data=b64encode('Hoàn 350.000'.encode()).decode())
    again = post_dx(site, letter, path + '/documents')
    assert again['result']['explained_vnd'] == -10000 and again['result']['disputed']


def test_spreadsheet_and_scope(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    book, buf = Workbook(), BytesIO()
    book.active.append(HEADER.split(','))
    book.active.append(['O1', 'R', 'refund', -100000, 'Hoàn tất', AT])
    book.save(buf)
    out = post_dx(site, dict(doc(kind='BANK', name='bank.xlsx'), data=b64encode(buf.getvalue()).decode()),
                  path + '/documents')
    assert out['result']['explained_vnd'] == 100000
    out = post_dx(site, doc(REFUND, key='ledger', kind='REFUND_LEDGER'), path + '/documents')
    assert out['result']['explained_vnd'] == 100000
    post_dx(site, doc(FEE, key='ledger', kind='PARTNER_STATEMENT'), path + '/documents', 400)
