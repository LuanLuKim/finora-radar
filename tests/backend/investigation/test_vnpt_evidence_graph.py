"""H5. Which rows carry a conclusion, and which conclusions a changed row can move."""
from dataclasses import replace

import pytest
from tests_vnpt_evidence import batch, contract, credit, index, order, row, world

from backend.investigation.evidence_graph import Graph
from backend.investigation.sufficiency import AMOUNT, PSP, READY, RECEIVED, assess_all, reassess


def shared():
    """Two orders in batch B1, one order alone in B2."""
    return [*order(), *order(oid='O2', txn='T2', line='L2'), batch(net=1_956_000), credit(amount=1_956_000),
            *order(oid='O3', txn='T3', batch='B2', line='L3'), batch(key='B2'), credit(key='C2', ref='REF-B2'), contract()]


def moved(before, after, **options):
    graph, old = Graph(), index(before)
    first = assess_all(old, graph)
    out = reassess(old, index(after), graph, first, **options)
    full = assess_all(index(after), Graph())
    assert out['results'] == full
    return out


def test_why_walks_from_the_conclusion_to_the_records():
    graph = Graph()
    assess_all(index(), graph)
    why = graph.why(('M1', 'O1', READY))
    assert why['complete'] and {'bank_statement:C1', 'contracts:K1', 'settlements:B1'} <= {n['id'] for n in why['nodes']}
    assert all(edge['source'] and edge['target'] and edge['relation'] for edge in why['edges'])


def test_a_withdrawn_credit_moves_every_order_of_the_shared_batch_only():
    out = moved(shared(), [r for r in shared() if r.key != 'C1'])
    assert out['changed'] == [('M1', o, c) for o in ('O1', 'O2') for c in sorted((AMOUNT, READY, RECEIVED))]
    assert out['orders_reassessed'] == 2 and out['orders_total'] == 3 and out['rows_read'] < out['full_rows_read']


def test_a_late_file_is_found_through_the_lookup_that_returned_nothing():
    early = [r for r in shared() if r.key != 'C2']
    out = moved(early, shared())
    assert {c[1] for c in out['changed']} == {'O3'} and out['orders_reassessed'] == 1


def test_a_late_fee_addendum_reaches_orders_that_looked_settled():
    out = moved(shared(), [*shared(), contract('K2', 180)])
    assert {c for c in out['changed']} == {('M1', o, c) for o in ('O1', 'O2', 'O3') for c in (AMOUNT, READY)}


def test_a_duplicate_copy_changes_nothing():
    out = moved(shared(), [*shared(), credit(key='C1-COPY', amount=1_956_000, copy_of='bank_statement:C1')])
    assert out['changed'] == []


def test_a_row_that_moves_between_batches_touches_both():
    rows = shared()
    at = next(i for i, r in enumerate(rows) if r.key == 'L2-1')
    changed = [*rows[:at], replace(rows[at], fields={**rows[at].fields, 'settlement_id': 'B2'}), *rows[at + 1:]]
    assert {c[1] for c in moved(rows, changed)['changed']} == {'O1', 'O2', 'O3'}


def test_two_merchants_with_the_same_local_ids_stay_apart():
    rows = [*world(), *order('M2'), batch('M2'), credit('M2'), replace(contract(), merchant_id='M2')]
    out = moved(rows, [r for r in rows if not (r.merchant_id == 'M2' and r.kind == 'bank_statement')])
    assert {c[0] for c in out['changed']} == {'M2'}


def test_a_replacement_cycle_ends_and_proves_nothing():
    loop = [credit(key='C1', replaced_by='C2'), credit(key='C2', replaced_by='C1')]
    rows = [r for r in world() if r.kind != 'bank_statement'] + loop
    graph = Graph()
    found = assess_all(index(rows), graph)
    assert found['M1', 'O1', RECEIVED]['status'] != 'VERIFIED' and found['M1', 'O1', PSP]['status'] == 'VERIFIED'
    assert graph.why(('M1', 'O1', RECEIVED))['complete']


def test_a_replaced_row_stands_until_its_replacement_is_known():
    rows = [replace(r, replaced_by='C5') if r.key == 'C1' else r for r in world()]
    assert assess_all(index(rows), Graph())['M1', 'O1', RECEIVED]['status'] == 'VERIFIED'


def test_a_cut_walk_says_it_is_incomplete():
    graph = Graph()
    assess_all(index(), graph)
    assert not graph.why(('M1', 'O1', READY), limit=3)['complete']


def test_a_row_without_its_link_field_is_reported_and_moves_nothing():
    out = moved(shared(), [*shared(), row('bank_statement', 'C7', end_to_end_id=None, account_no='ACC', amount_vnd=5)])
    assert out['unplaced_ids'] == ['bank_statement:C7'] and out['changed'] == []


def test_a_new_order_is_assessed():
    out = moved(world(), [*world(), *order(oid='O2', txn='T2', batch='B2', line='L2')])
    assert ('M1', 'O2', PSP) in out['changed']


def test_an_unknown_conclusion_is_refused():
    with pytest.raises(KeyError):
        Graph().why(('M1', 'O1', READY))
