"""Files with Vietnamese headers from the shop, the gateway and the bank change the Radar report through the normal import."""
from base64 import b64encode

from tests_vnpt_site import BASE, MID, site        # noqa: F401 - site is a fixture

from backend.data_integration.merchant_files import LABELS

DAY = '2026-11-25'
STATEMENT = dict(merchant_id=MID, statement_line_id='FT-0001', bank_name='Ngân hàng mô phỏng', booking_date='19/11/2026', value_date='19/11/2026',
                 credit_vnd='6.000.000', debit_vnd='', balance_after_vnd='526.000.000', description='Quyet toan STL-510046',
                 bank_ref='SYNBANK900046', end_to_end_id='P1E2E510046', transaction_at='19/11/2026 16:30')


def table(row):
    names = {'credit_vnd': 'Ghi có', 'debit_vnd': 'Ghi nợ', **LABELS}
    return ';'.join(names.get(k, k) for k in row) + '\n' + ';'.join(str(v) for v in row.values()) + '\n'


def load(site, row, source):                       # noqa: F811
    path, body = f'/api/merchants/{MID}/source-import/', dict(auto=True, file=dict(data=b64encode(table(row).encode()).decode()))
    seen = site('POST', path + 'inspect', body)[1]
    assert seen.get('source') == source, seen
    body['release_id'] = seen['release_id']
    preview = site('POST', path + 'preview', body)[1]
    assert preview['can_apply'], preview
    applied = site('POST', path + 'apply', dict(body, preview_id=preview['preview_id']))[1]
    assert applied['applied'], applied


def flow(site):                                    # noqa: F811
    return site('GET', BASE + '/overview')[1]['cashflow']


def test_a_late_statement_settles_the_unverified_amount(site):      # noqa: F811
    assert (flow(site)['verified_received_vnd'], flow(site)['unverified_vnd']) == (470_000_000, 6_000_000)
    load(site, STATEMENT, 'bank_statement')
    after = flow(site)
    assert (after['verified_received_vnd'], after['unverified_vnd'], after['expected_net_vnd']) == (476_000_000, 0, 492_000_000)
    assert after['is_complete']


def test_one_new_sale_travels_from_the_till_to_the_bank(site):      # noqa: F811
    before = flow(site)
    amount, order = 1_000_000, 'ORD-900001'
    load(site, dict(order_id=order, merchant_id=MID, channel_code='POS', channel_order_ref='990001', order_time=DAY + 'T09:00:00+07:00',
                    fulfillment_status='delivered', currency='VND', gmv_vnd=amount, customer_payable_vnd=amount, seller_basis_vnd=amount), 'sales_orders')
    load(site, dict(payment_id='PAY-900001-1', merchant_id=MID, order_id=order, channel_code='POS', provider_code='P01', method_code='VIETQR',
                    provider_txn_id='P1T900001', initiated_at=DAY + 'T09:01:00+07:00', completed_at=DAY + 'T09:02:00+07:00', status='success',
                    amount_vnd=amount, fee_vnd=0, net_vnd=amount), 'payments')
    sold = flow(site)
    assert sold['gross_order_vnd'] == before['gross_order_vnd'] + amount and sold['verified_received_vnd'] == before['verified_received_vnd']
    load(site, dict(settlement_id='STL-900001', merchant_id=MID, provider_code='P01', settlement_date='2026-11-26', status='paid',
                    gross_credit_vnd=amount, gross_debit_vnd=0, net_vnd=amount, bank_reference='P1E2E900001'), 'settlements')
    load(site, dict(line_id='STL-900001-001', settlement_id='STL-900001', merchant_id=MID, provider_code='P01', channel_order_ref='990001',
                    provider_txn_id='P1T900001', line_type='sale', amount_vnd=amount), 'settlement_lines')
    load(site, dict(STATEMENT, statement_line_id='FT-0002', booking_date='26/11/2026', value_date='26/11/2026', credit_vnd='1.000.000',
                    description='Quyet toan STL-900001', bank_ref='SYNBANK900001', end_to_end_id='P1E2E900001', transaction_at='26/11/2026 16:30'), 'bank_statement')
    done = flow(site)
    assert done['verified_received_vnd'] == before['verified_received_vnd'] + amount
    assert all(done[k] == before[k] for k in ('pending_vnd', 'outstanding_vnd', 'unverified_vnd'))
