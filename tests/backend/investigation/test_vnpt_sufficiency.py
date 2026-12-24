"""H6. A conclusion is allowed only when its own evidence is complete at the observation time."""
from tests_vnpt_evidence import AS_OF, batch, contract, credit, index, order, row, world

from backend.investigation.sufficiency import (AMOUNT, CONFLICTING, INSUFFICIENT, PSP, READY, RECEIVED, SUPPORTED,
                                               UNAVAILABLE, VERIFIED, evaluate)


def judge(rows, claim, oid='O1', mid='M1', as_of=AS_OF):
    return evaluate(index(rows, as_of), mid, oid)[claim]


def without(kind, rows=None):
    return [r for r in rows or world() if r.kind != kind]


def test_a_complete_order_is_verified_with_the_rows_that_prove_it():
    found = evaluate(index(), 'M1', 'O1')
    assert {c: r['status'] for c, r in found.items()} == dict.fromkeys((PSP, RECEIVED, AMOUNT, READY), VERIFIED)
    assert 'bank_statement:C1' in found[RECEIVED]['supporting_ids'] and found[AMOUNT]['policy_version'] == 'K1'
    assert found[RECEIVED]['as_of'] == AS_OF and not found[READY]['missing_requirements']


def test_a_partner_file_alone_never_proves_the_money_arrived():
    rows = without('bank_statement')
    assert judge(rows, PSP)['status'] == VERIFIED
    got = judge(rows, RECEIVED)
    assert got['status'] == SUPPORTED and got['missing_requirements'] == ['BANK_CREDIT'] and not got['conflicting_ids']
    assert judge(rows, READY)['status'] == INSUFFICIENT


def test_a_statement_known_to_be_missing_is_unavailable_not_denied():
    gap = row('source_gaps', 'G1', source='bank:2026-11-04')
    assert judge([*without('bank_statement'), gap], RECEIVED)['status'] == UNAVAILABLE


def test_a_batch_file_with_a_lost_line_cannot_allocate_the_credit():
    rows = [*world(), *order(oid='O2', txn='T2', line='L2')]             # batch total now covers one order only
    got = judge(rows, RECEIVED)
    assert got['status'] == SUPPORTED and 'BATCH_LINES' in got['missing_requirements']


def test_two_signed_fee_terms_for_the_same_day_conflict():
    got = judge([*world(), contract('K2', 180)], AMOUNT)
    assert got['status'] == CONFLICTING and got['conflicting_ids'] == ['contracts:K1', 'contracts:K2']


def test_a_fee_above_the_contract_conflicts():
    rows = [*order(fee=30_000), batch(net=970_000), credit(amount=970_000), contract()]
    assert judge(rows, RECEIVED)['status'] == VERIFIED
    assert judge(rows, AMOUNT)['status'] == CONFLICTING


def test_a_reversed_credit_no_longer_proves_receipt():
    got = judge([*world(), credit(key='C2', amount=-978_000)], RECEIVED)
    assert got['status'] == INSUFFICIENT and got['conflicting_ids'] == ['bank_statement:C2']


def test_two_copies_of_one_source_count_once_and_two_sources_do_not():
    copy = credit(key='C9', copy_of='bank_statement:C1')
    assert judge([*world(), copy], RECEIVED)['status'] == VERIFIED
    assert judge([*world(), credit(key='C9')], RECEIVED)['status'] == CONFLICTING


def test_late_evidence_counts_only_from_the_moment_it_exists():
    late = [*without('bank_statement'), credit()]
    late[-1] = type(late[-1])('M1', 'bank_statement', 'C1', late[-1].fields, 'bank_statement:C1', '2026-12-01T09:00:00+07:00')
    assert judge(late, RECEIVED, as_of='2026-11-30T23:59:59+07:00')['status'] == SUPPORTED
    assert judge(late, RECEIVED)['status'] == VERIFIED


def test_another_merchant_or_a_restricted_row_proves_nothing_and_is_not_named():
    for extra in (credit(mid='M2', key='SECRET'), credit(key='SECRET', permitted=False)):
        got = judge([*without('bank_statement'), extra], RECEIVED)
        assert got['status'] == SUPPORTED and 'SECRET' not in str(got)


def test_a_refund_line_needs_its_refund_record():
    rows = [*order(), row('settlement_lines', 'L1-3', settlement_id='B1', provider_txn_id='T1', line_type='refund', amount_vnd=-100_000),
            batch(net=878_000), credit(amount=878_000), contract()]
    got = judge(rows, AMOUNT)
    assert got['status'] == INSUFFICIENT and got['missing_requirements'] == ['REFUND_RECORD']
    done = row('refunds', 'R1', order_id='O1', status='completed', amount_vnd=100_000, provider_refund_id='PR1')
    assert judge([*rows, done], AMOUNT)['status'] == VERIFIED


def test_an_open_obligation_blocks_the_proposal_to_resolve():
    got = judge([*world(), row('obligations', 'OB1', order_id='O1', obligation_id='OB1')], READY)
    assert got['status'] == INSUFFICIENT and got['missing_requirements'] == ['OPEN_OBLIGATION']


def test_an_unknown_order_is_insufficient():
    assert {r['status'] for r in evaluate(index(), 'M1', 'NOPE').values()} == {INSUFFICIENT}


def test_a_fee_term_of_another_partner_is_not_a_conflict():
    rows = [type(r)(r.merchant_id, r.kind, r.key, {**r.fields, 'provider_code': 'P1'}, r.source_id, r.available_at)
            if r.kind in ('payments', 'contracts') else r for r in world()]
    assert judge([*rows, contract('K2', 180, provider_code='P2')], AMOUNT)['status'] == VERIFIED
