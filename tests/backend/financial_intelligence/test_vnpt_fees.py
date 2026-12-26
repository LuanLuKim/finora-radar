"""One contractual fee formula, one independent check and a replayable policy."""
from dataclasses import replace
from datetime import date, datetime
from random import Random

import pytest
from tests_vnpt import AS_OF, MID, evaluate, render, world

from backend.common import money
from backend.financial_intelligence import scenarios
from backend.financial_intelligence.engine import evaluate as release
from backend.financial_intelligence.forecast import expected_components
from backend.investigation import sufficiency
from backend.orchestrator.assurance import evidence_rows
from backend.policy_catalog.resolver import _fee

BEFORE = '2026-11-10T10:00:00+07:00'
AFTER = '2026-11-21T10:00:00+07:00'
RECEIVED = '2026-11-20T10:00:00+07:00'


def test_payment_fee_integer_bounds_and_order():
    assert hasattr(money, 'processing_fee')
    fee = money.processing_fee
    assert fee(100_000, 200, min_vnd=5000) == 5000
    assert fee(10_000_000, 200, max_vnd=100_000) == 100_000
    assert fee(10_000_000, 200, 1000, max_vnd=100_000) == 101_000
    assert fee(2500, 2) == 1
    assert fee(5000, 10, 25, 0, 0) == 25
    for args in [(-1, 2), (1, -2), (1, 2, -3), (1, 2, 3, -4), (1, 2, 3, 4, -5),
                 (1, 2, 3, 5, 4), (True, 2), (1.5, 2), (1, None)]:
        with pytest.raises(ValueError):
            fee(*args)


def test_independent_second_opinion_over_1000_cases():
    assert hasattr(sufficiency, '_processing_fee')
    rng = Random(25071)
    for _ in range(1000):
        amount, bps, fixed = rng.randrange(10**9), rng.randrange(10001), rng.randrange(5000)
        low = rng.choice([None, rng.randrange(10**5)])
        high = rng.choice([None, rng.randrange(low or 0, 10**8)])
        assert money.processing_fee(amount, bps, fixed, low, high) == sufficiency._processing_fee(
            amount, bps, fixed, low, high)
        assert money.processing_fee(amount, bps, fixed) == money.bps_fee(amount, bps) + fixed


def test_scenario_minimum_on_each_side_of_midnight():
    terms = scenarios.Terms('K', 'P', 'CARD', date(2026, 1, 1), None, 200, 2, 16, 1000, min_vnd=5000)
    change = replace(terms, policy_id='A', effective_from=date(2026, 11, 1), min_vnd=7000)
    sales = [scenarios.Sale(str(i), MID, 'P', 'CARD', 100_000, datetime.fromisoformat(stamp))
             for i, stamp in enumerate(['2026-10-31T23:59:59+07:00', '2026-11-01T00:00:00+07:00'])]
    def run(other):
        return scenarios.compare(sales, [terms], other, as_of=AS_OF.date(), holidays=frozenset(), release_id='R')
    out = run([replace(terms, effective_to=date(2026, 10, 31)), change])
    assert out['baseline']['fee_vnd'] == 12000 and out['scenario']['fee_vnd'] == 14000
    assert out['changed_ids'] == ['1']
    assert 'kế toán' in ' '.join(out['assumptions'])
    assert run([terms, change])['status'] == 'INSUFFICIENT'


def test_old_package_contract_digest(tmp_path):
    old = evaluate(tmp_path, world())
    assert old.context.policy.policy_id == 'POL-ef3d95a0c0905274'
    assert old.snapshot.snapshot_digest == 'c3dafbd7eaaf3da9c159a58290c8734fdd766efa8f6ea3b3dc1a111c06164e36'
    assert old.release.release_id == 'REL-4ef48ea3d257196828f5d280'


@pytest.fixture
def amended(tmp_path):
    data = render(world())
    contracts = data['merchant_provider_contracts']
    term = next(r for r in contracts if r['merchant_id'] == MID and r['method_code'] == 'CARD'
                and r['effective_from'] == '2026-11-01')
    contracts.append(dict(term, contract_id='Annex', min_vnd=5100, max_vnd=5200,
                          fixed_fee_vnd=1000, received_at=RECEIVED, supersedes=term['contract_id']))
    return evaluate(tmp_path, tables=data), term['contract_id']


def test_annex_received_late_and_conflicting_terms(amended):
    result, previous = amended
    policy = result.context.policy
    def resolve(p, at):
        return p.resolve(MID, 'P01', 'CARD', date(2026, 11, 3), known_at=at)

    assert resolve(policy, BEFORE).candidates[0].contract_id == previous
    assert resolve(policy, datetime.fromisoformat('2026-11-20T02:59:59Z')).candidates[0].contract_id == previous
    current = resolve(policy, RECEIVED)
    annex, = current.candidates
    assert current.status == 'resolved' and annex.contract_id == 'Annex'
    assert annex.received_at == RECEIVED and annex.supersedes == previous
    assert expected_components({}, annex, 100_000)['payment_fee'] == -6100
    assert 'kế toán' in _fee(annex, None, True)
    for patch in [dict(supersedes=None), dict(supersedes='unknown'), dict(supersedes='Annex'),
                  dict(supersedes=previous, rail_code='other')]:
        revised = replace(policy, contracts=tuple(replace(t, **patch) if t == annex else t for t in policy.contracts))
        assert resolve(revised, AFTER).status == 'conflict'
    with pytest.raises(ValueError):
        resolve(policy, '2026-11-20T10:00:00')


def test_new_conclusion_and_replay_with_same_input(amended):
    result, previous = amended
    def at(stamp):
        return release(replace(result.context, as_of=datetime.fromisoformat(stamp)))
    old, current = at(BEFORE), at(AFTER)
    assert at(BEFORE).release_id == old.release_id != current.release_id
    assert previous in {o.expected.contract_id for o in old.orders}
    assert 'Annex' not in {o.expected.contract_id for o in old.orders}
    assert 'Annex' in {o.expected.contract_id for o in current.orders}
    evidence = next(r for r in evidence_rows(result.context, result.release) if r.key == 'Annex')
    assert evidence.fields['min_vnd'] == 5100 and evidence.fields['max_vnd'] == 5200
    assert evidence.available_at == RECEIVED


def test_independent_policy_selection_and_unsupported_fee():
    from backend.investigation.evidence_graph import Row, build
    def row(kind, key, **fields):
        return Row(MID, kind, key, fields, key)
    def term(key, **fields):
        return row('contracts', key, method_code='CARD', effective_from='2026-11-01',
                   fixed_fee_vnd=1000, percent_bps=200, **fields)
    source = [
        row('sales_orders', 'O', order_id='O', customer_payable_vnd=100_000),
        row('payments', 'P', order_id='O', provider_txn_id='T', completed_at='2026-11-02',
            method_code='CARD', amount_vnd=100_000, status='success'),
        row('settlements', 'B', settlement_id='B', net_vnd=94_000, status='paid', bank_reference='R'),
        row('settlement_lines', 'S', settlement_id='B', provider_txn_id='T', amount_vnd=100_000, line_type='sale'),
        row('settlement_lines', 'F', settlement_id='B', provider_txn_id='T', amount_vnd=-6000, line_type='payment_fee'),
        row('bank_statement', 'C', end_to_end_id='R', amount_vnd=94_000),
    ]
    def judge(at, *terms):
        return sufficiency.evaluate(build([*source, *terms], at), MID, 'O')[sufficiency.AMOUNT]
    old = term('K', min_vnd=5000)
    annex = term('L', min_vnd=7000, supersedes='K', received_at=RECEIVED)
    assert judge(BEFORE, old, annex)['status'] == sufficiency.VERIFIED
    assert judge(AFTER, old, annex)['status'] == sufficiency.CONFLICTING
    assert 'FEE_TERM_SUPPORTED' in judge(AFTER, term('T', tiers=[100]))['missing_requirements']


def test_assurance_scenario_uses_the_active_annex(amended):
    from backend.orchestrator.assurance import scenario
    result, _ = amended
    capture = next(r for r in result.snapshot.records('payments') if r.get('method_code') == 'CARD'
                   and r.get('status') == 'success' and r.get('completed_at').date() >= date(2026, 11, 1))
    breakdown = [dict(order_id=capture.get('order_id'), bucket='fee', amount_vnd=1)]
    state = dict(ctx=result.context, release=result.release, flow=dict(orders=1, breakdown=breakdown))
    out = scenario(state, 'P01', 'CARD', date(2026, 11, 1), percent_bps=0)
    assert out['status'] == 'OK', out
    assert out['scenario']['fee_vnd'] == 6100
    assert 6100 <= out['baseline']['fee_vnd'] <= 6200
