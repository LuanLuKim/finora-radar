"""E1 to E5 on the generated package and the real engine."""
from tests_vnpt import MID, evaluate, edit, flow, render, slot, world

from scripts.vnpt.population import order_id

DEMO = dict(gross_order_vnd=500_000_000, valid_fee_vnd=5_000_000, valid_refund_vnd=3_000_000, expected_net_vnd=492_000_000,
            verified_received_vnd=470_000_000, pending_vnd=12_000_000, outstanding_vnd=4_000_000, unverified_vnd=6_000_000,
            confirmed_loss_vnd=None)


def test_e1_bridge_counts_repeated_documents_once(tmp_path):
    tables = render(world())
    row = next(r for r in tables['refunds'] if r['merchant_id'] == MID)
    tables['refunds'].append(dict(row, refund_id=row['refund_id'] + '-COPY'))
    out = flow(evaluate(tmp_path, tables=tables))
    assert {key: out[key] for key in DEMO} == DEMO and out['is_complete'] and not out['reason_codes']


def test_e1_breakdown_adds_up_to_every_total(tmp_path):
    out = flow(evaluate(tmp_path, world()))
    names = dict(fee='valid_fee_vnd', refund='valid_refund_vnd', received='verified_received_vnd', pending='pending_vnd',
                 outstanding='outstanding_vnd', unverified='unverified_vnd')
    for bucket, name in names.items():
        assert sum(r['amount_vnd'] for r in out['breakdown'] if r['bucket'] == bucket) == out[name]
    assert all(r['evidence_ids'] for r in out['breakdown'])


def test_e1_total_follows_the_source_events(tmp_path):
    w = world()
    sale = w.sales[slot(w, 'q3/0')]
    out = flow(evaluate(tmp_path, edit(w, 'q3/0', amount=sale.amount + 1_000_000)))
    assert out['gross_order_vnd'] == 501_000_000 and out['verified_received_vnd'] == 471_000_000 and out['is_complete']


def test_e2_money_inside_the_deadline_is_pending_not_lost(tmp_path):
    out = flow(evaluate(tmp_path, world()))
    rows = [r for r in out['breakdown'] if r['bucket'] == 'pending']
    assert sum(r['amount_vnd'] for r in rows) == 12_000_000 and {r['reason'] for r in rows} == {'WITHIN_DEADLINE'}
    assert out['confirmed_loss_vnd'] is None


def test_e3_overdue_amount_includes_the_ten_thousand_once(tmp_path):
    w = world()
    out = flow(evaluate(tmp_path, w))
    rows = {r['order_id']: r['amount_vnd'] for r in out['breakdown'] if r['bucket'] == 'outstanding'}
    assert rows[order_id(w, slot(w, 'q2/0'))] == 10_000 and sorted(rows.values()) == [10_000, 3_990_000]


def test_e4_known_amount_without_status_stays_unverified(tmp_path):
    out = flow(evaluate(tmp_path, world()))
    rows = [r for r in out['breakdown'] if r['bucket'] == 'unverified']
    assert sum(r['amount_vnd'] for r in rows) == 6_000_000 and len({r['batch_id'] for r in rows}) == 1


def test_e4_unknown_amount_is_null_and_never_zero(tmp_path):
    tables = render(world())
    tables['merchant_provider_contracts'] = [r for r in tables['merchant_provider_contracts'] if r['method_code'] != 'VIETQR']
    out = flow(evaluate(tmp_path, tables=tables))
    assert out['unverified_vnd'] is None and out['expected_net_vnd'] is None and out['gross_order_vnd'] is None
    assert not out['is_complete'] and 'EXPECTATION_UNKNOWN' in out['reason_codes']


def test_unallocated_credit_is_reported_apart(tmp_path):
    w = world()
    from datetime import date
    w.stray_credits.append(dict(merchant_id=MID, day=date(2026, 11, 12), amount=700_000, who='Nguoi gui', memo='CK', e2e=''))
    out = flow(evaluate(tmp_path, w))
    assert out['unallocated_vnd'] == 700_000 and out['verified_received_vnd'] == 470_000_000 and not out['is_complete']


def test_e5_stores_add_up_and_merchants_stay_apart(tmp_path):
    w = world()
    out = flow(evaluate(tmp_path / 'a', w))
    store = {order_id(w, i): s.store_id for i, s in enumerate(w.sales)}
    received = {}
    for row in out['breakdown']:
        if row['bucket'] == 'received':
            received[store[row['order_id']]] = received.get(store[row['order_id']], 0) + row['amount_vnd']
    assert set(received) == {'S951-01', 'S951-02'} and sum(received.values()) == 470_000_000
    other = flow(evaluate(tmp_path / 'b', w, mid='MCH-952'))
    assert other['gross_order_vnd'] != out['gross_order_vnd']
    assert not {r['order_id'] for r in other['breakdown']} & {r['order_id'] for r in out['breakdown']}
