"""Cross-check refund identity across CSV, XLSX and individual receipts."""
from backend.api.source_import import _detect_source
from tests_vnpt import MID
from test_vnpt_source_import import ORDER, session  # noqa: F401

PAY = ('payment_id;merchant_id;order_id;channel_code;provider_code;method_code;provider_txn_id;'
       'initiated_at;completed_at;status;amount_vnd\n'
       f'P11;{MID};O11;POS;P01;CARD;TX11;2026-11-21T10:00;2026-11-21T10:01;success;63000\n')
AT = '2026-11-22T11:00'
REFUND = dict(refund_id='R11', merchant_id=MID, payment_id='P11', provider_refund_id='EXT11',
              order_id='O11', status='completed', amount_vnd=30000, requested_at='', completed_at=AT)
RECEIPTS = f'/api/merchants/{MID}/receipts/'


def refund(s, *rows, **options):
    lines = [';'.join(REFUND)] + [';'.join(map(str, {**REFUND, **row}.values())) for row in rows]
    return s.mapped('refunds', '\n'.join(lines), **options)


def parents(s, payments=PAY):
    return s.mapped('payments', payments), s.mapped('sales_orders', ORDER)


def receipt(s, **change):
    data = dict(REFUND, **change)
    text = ('merchant_id;order_id;payment_id;refund_id;amount_vnd;status;occurred_at\n'
            '{merchant_id};{order_id};{payment_id};{provider_refund_id};{amount_vnd};{status};{completed_at}')
    body = dict(release_id=s.head['release_id'], csv=text.format(**data))
    response = s.request('preview', body, path=RECEIPTS)
    return response, dict(body, confirm=True, preview_id=response['preview_id'])


def remaining(s):
    order = next(o for o in s.api.binding(MID)[1].orders if o.order_id == 'O11')
    return order.refund_balance['remaining_vnd']


def test_catalog_and_unambiguous_examples(session):
    sources = {row['key']: row for row in session.request('catalog')['sources']}
    assert 'refunds' in sources
    assert len(sources) == 9
    assert {f['key'] for f in sources['refunds']['fields'] if f['required']} == {
        'refund_id', 'merchant_id', 'payment_id', 'provider_refund_id', 'status', 'amount_vnd'}
    examples = {
        'sales_orders': ORDER.partition('\n')[0].replace(';', ' '),
        'payments': PAY.partition('\n')[0].replace(';', ' '),
        'refunds': ' '.join(REFUND),
        'bank_statement': 'statement_line_id merchant_id booking_date amount_vnd bank_ref',
        'cod_shipments': 'shipment_id order_id merchant_id carrier cod_amount_vnd remittance_status',
        'settlements': 'settlement_id merchant_id provider_code settlement_date status net_vnd',
        'settlement_lines': 'line_id settlement_id merchant_id provider_code line_type amount_vnd',
        'ar_subledger': 'merchant_id order_id updated_at open_ar_vnd',
        'cash_drawer_daily': 'merchant_id business_date expected_cash_vnd counted_cash_vnd variance_vnd',
    }
    assert set(sources) == set(examples)
    for key, headers in examples.items():
        assert _detect_source(headers.split())[0] == key


def test_reversed_bundle_partial_full_replay_and_restart(session):
    s = session
    s.apply(s.stage(refund(s, {}, {}, dict(refund_id='R12')), *parents(s)))
    assert remaining(s) == 33000
    assert s.stage(refund(s, dict(refund_id='R13')))[0]['duplicate']
    assert s.stage(refund(s, dict(refund_id='R13', amount_vnd=30001)))[0]['errors']
    assert receipt(s)[0]['duplicate']
    assert receipt(s, amount_vnd=30001)[0]['rows'][0]['action'] == 'error'
    final = dict(refund_id='R14', provider_refund_id='EXT14', amount_vnd=33000)
    s.apply(s.stage(refund(s, final)))
    s.restart()
    assert remaining(s) == 0
    assert sum(r.get('payment_id') == 'P11' for r in s.snapshot.records('refunds')) == 2


def test_receipt_then_file_is_one_provider_event(session):
    s = session
    s.apply(s.stage(*parents(s)))
    preview, cmd = receipt(s)
    assert preview['can_apply'], preview
    assert s.request('apply', cmd, path=RECEIPTS)['applied']
    assert s.stage(refund(s, {}))[0]['duplicate']
    assert s.stage(refund(s, dict(amount_vnd=30001)))[0]['errors']
    s.restart()
    assert remaining(s) == 33000


def test_wrong_identity_status_amount_or_dates(session):
    s = session
    s.apply(s.stage(*parents(s)))
    for change in [dict(payment_id='unknown'), dict(order_id='bad'), dict(provider_refund_id=''),
                   dict(status='other'), dict(amount_vnd=0), dict(amount_vnd=-10), dict(completed_at=''),
                   dict(status='pending', completed_at=''), dict(requested_at='2026-11-23'),
                   dict(completed_at='2026-12-03'), dict(requested_at='2026-11-20')]:
        result, _ = s.stage(refund(s, change))
        assert result['errors'] and not result['can_apply'], change
    s.apply(s.stage(refund(s, dict(status='failed', completed_at=''))))
    assert remaining(s) == 63000
    for change in (dict(provider_refund_id='new'), dict(payment_id='new')):
        assert s.stage(refund(s, change, correction=True))[0]['errors']


def test_provider_scope_and_payment_replay(session):
    s = session
    _, payment = PAY.splitlines()
    replay = payment.replace('P11;', 'COPY;')
    other = payment.replace('P11;', 'P12;').replace(';P01;', ';P02;')
    payments = PAY + replay + '\n' + other + '\n'
    a = dict(payment_id='COPY')
    b = dict(payment_id='P12', refund_id='R12')
    s.apply(s.stage(refund(s, a, b), *parents(s, payments)))
    assert remaining(s) == 66000
    assert receipt(s)[0]['duplicate']
    assert receipt(s, payment_id='P12')[0]['duplicate']
    assert receipt(s, payment_id='missing')[0]['rows'][0]['action'] == 'error'


def test_optional_order_and_pending_correction(session):
    s = session
    pending = dict(order_id='', requested_at=AT, completed_at='', status='pending')
    s.apply(s.stage(refund(s, pending), *parents(s)))
    assert remaining(s) == 63000
    done = dict(pending, completed_at='2026-11-23T13:00', status='completed')
    s.apply(s.stage(refund(s, done, correction=True)))
    assert remaining(s) == 33000
    assert receipt(s, completed_at=done['completed_at'])[0]['duplicate']


def test_two_providers_same_external_receipt(session):
    s = session
    _, payment = PAY.splitlines()
    other = payment.replace('P11;', 'P12;').replace(';P01;', ';P02;')
    s.apply(s.stage(*parents(s, PAY + other)))
    for pid in ('P11', 'P12'):
        preview, cmd = receipt(s, payment_id=pid)
        assert preview['can_apply'], preview
        assert s.request('apply', cmd, path=RECEIPTS)['applied']
    assert remaining(s) == 66000
    assert receipt(s, payment_id='P11')[0]['duplicate']
    assert receipt(s, payment_id='P12')[0]['duplicate']


def test_receipt_wrong_charge_preserves_unlinked_marker(session):
    s = session
    s.apply(s.stage(*parents(s)))
    bad = receipt(s, order_id='O12')[0]
    assert not bad['can_apply'] and bad['rows'][0]['unlinked']


def test_recheck_merged_dates_on_corrections(session):
    s = session
    pending = dict(requested_at=AT, completed_at='', status='pending')
    s.apply(s.stage(refund(s, pending), *parents(s)))

    def partial(**changes):
        fields = dict(REFUND, **changes)
        fields.pop('requested_at' if fields['status'] == 'completed' else 'completed_at')
        raw = ';'.join(fields) + '\n' + ';'.join(map(str, fields.values()))
        return s.stage(s.mapped('refunds', raw, correction=True))

    assert partial(completed_at='2026-11-22T10:59')[0]['errors']
    s.apply(partial(completed_at='2026-11-22T11:05'))
    assert partial(**pending)[0]['errors']


def test_replay_id_remains_bound_after_restart(session):
    s = session
    _, payment = PAY.splitlines()
    replay = payment.replace('P11;', 'COPY;')
    s.apply(s.stage(*parents(s, PAY + replay)))
    s.restart()
    assert s.stage(s.mapped('payments', PAY.splitlines()[0] + '\n' + replay.replace('TX11', 'TX12')))[0]['errors']
    s.apply(s.stage(refund(s, dict(payment_id='COPY'))))
    assert remaining(s) == 33000
    assert receipt(s, payment_id='COPY')[0]['duplicate']
    assert receipt(s, payment_id='P11')[0]['duplicate']
