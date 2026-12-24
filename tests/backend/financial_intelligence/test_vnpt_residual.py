"""A1 to A6. Pairing a code never closes money that is still owed."""
import random
from dataclasses import replace

from tests_vnpt import MID, edit, evaluate, render, slot, world

from backend.financial_intelligence.assurance import build_residual
from scripts.vnpt.population import build_clean, order_id
from tests_vnpt import CONFIG


def residual(result, w, *names):
    return build_residual(result.release, [order_id(w, slot(w, name)) for name in names])


def test_a1_code_difference_alone_owes_nothing(tmp_path):
    w = world()
    assert w.sales[slot(w, 'q1/0')].partner_code == 'QR-123'
    out = residual(evaluate(tmp_path, w), w, 'q1/0')
    assert out['is_settled'] and out['obligations'] == [] and out['receivable_vnd'] == 0


def test_a2_code_difference_keeps_the_missing_ten_thousand(tmp_path):
    w = world()
    out = residual(evaluate(tmp_path, w), w, 'q2/0')
    assert [(o['amount_vnd'], o['direction']) for o in out['obligations']] == [(10_000, 'receivable')] and not out['is_settled']


def test_a3_opposite_differences_do_not_cancel(tmp_path):
    w = edit(world(), 'q1/0', extra_fee=-10_000)
    out = residual(evaluate(tmp_path, w), w, 'q1/0', 'q2/0')
    # The engine records a fee below contract as an unexplained difference, so the order stays under review.
    result = evaluate(tmp_path / 'again', w)
    codes = {f.code for f in result.release.findings if f.scope_id == order_id(w, slot(w, 'q1/0'))}
    assert out['receivable_vnd'] == 10_000 and 'ENG_UNEXPLAINED_RESIDUAL' in codes and not out['is_settled']


def test_a4_one_refund_seen_twice_is_one_obligation(tmp_path):
    w = edit(world(), 'q3/0', captures=2)
    result = evaluate(tmp_path, w)
    out = residual(result, w, 'q3/0')
    owed = [o for o in out['obligations'] if o['direction'] == 'customer_payable']
    assert len(owed) == 1 and out['customer_payable_vnd'] == 3_100_000
    item = next(o for o in result.release.obligations if o.obligation_id == owed[0]['obligation_id'])
    twin = replace(result.release, obligations=[*result.release.obligations, replace(item), replace(item, obligation_id='OBL-copy')])
    assert build_residual(twin, out['order_ids'])['customer_payable_vnd'] == 3_100_000


def test_a5_short_credit_for_two_orders_stays_on_the_batch(tmp_path):
    w = build_clean(CONFIG, 'demo', 44)
    tables = render(w)
    pair = [order_id(w, slot(w, f'shared/{i}')) for i in range(2)]
    txns = {p['provider_txn_id'] for p in tables['payments'] if p['order_id'] in pair}
    sid = next(l['settlement_id'] for l in tables['settlement_lines'] if l['provider_txn_id'] in txns)
    ref = next(s['bank_reference'] for s in tables['settlements'] if s['settlement_id'] == sid)
    next(b for b in tables['bank_statement'] if b['end_to_end_id'] == ref)['amount_vnd'] -= 50_000
    result = evaluate(tmp_path, tables=tables)
    out = build_residual(result.release, pair)
    assert out['batch_reviews'] and out['batch_reviews'][0]['order_ids'] == sorted(pair)
    assert out['receivable_vnd'] == 0 and not out['is_settled']
    assert all(o.attributed_receipt_vnd is None for o in result.release.orders if o.order_id in pair)


def test_a6_before_the_deadline_is_pending(tmp_path):
    w = world()
    out = residual(evaluate(tmp_path, w), w, 'recent/0')
    assert out['pending_vnd'] == 5_000_000 and out['receivable_vnd'] == 0 and not out['is_settled']


def test_a6_overdue_without_a_usable_statement_is_unknown(tmp_path):
    w = world()
    tables = render(w)
    tables['bank_statement'] = [r for r in tables['bank_statement'] if r['merchant_id'] != MID]
    from scripts.vnpt.exporter import write_package
    from backend.api.pipeline import run_pipeline
    from tests_vnpt import AS_OF
    write_package(tmp_path, tables)
    (tmp_path / 'data/bank_statement.csv').unlink()
    result = run_pipeline(tmp_path, AS_OF, {MID}).results[0]
    out = residual(result, w, 'november/0')
    assert out['unknown_order_ids'] and not out['is_settled']


def test_result_does_not_depend_on_input_order(tmp_path):
    release = evaluate(tmp_path, world()).release
    ids = [o.order_id for o in release.orders]
    want = build_residual(release, ids)
    rng = random.Random(7)
    for _ in range(3):
        rng.shuffle(ids)
        mixed = replace(release, orders=rng.sample(release.orders, len(release.orders)),
                        obligations=rng.sample(release.obligations, len(release.obligations)))
        assert build_residual(mixed, ids) == want


def test_empty_scope_does_not_grow(tmp_path):
    out = build_residual(evaluate(tmp_path, world()).release, [])
    assert out['order_ids'] == [] and out['obligations'] == [] and not out['is_settled']
