from backend.investigation.discrepancy import settle


def test_rank_skips_unready_and_stops_on_cost_or_no_options():
    from backend.investigation.discrepancy_next import next_sources

    result = settle(83700, [])
    first = next_sources(result, {}, 10)
    assert first['next']['evidence_id'] == 'PARTNER_ADJUSTMENTS'
    assert first['question']['amount_vnd'] == 83700
    wait = next_sources(result, {'PARTNER_ADJUSTMENTS': 'mai'}, 10)
    assert wait['next']['evidence_id'] != 'PARTNER_ADJUSTMENTS'
    assert wait['waiting'][0]['owner'] == 'Đối tác' and wait['waiting'][0]['until'] == 'mai'
    empty = next_sources(result, {}, 0)
    assert empty['stop_reason'] == 'BUDGET_EXHAUSTED' and not empty['question']
    seen = [r['evidence_id'] for r in first['ranking']]
    exhausted = next_sources(dict(result, seen=seen), {}, 10)
    assert exhausted['stop_reason'] == 'UNKNOWN_NO_USEFUL_SOURCE' and exhausted['next'] is None


def test_pending_dispute_stops_even_if_money_balances():
    from backend.investigation.discrepancy_next import next_sources

    plan = next_sources(dict(settle(0, []), disputed=['letter'], status='OPEN'), {}, 10)
    assert plan['stop_reason'] == 'HUMAN_REVIEW' and plan['next'] is None


def test_breakdown_retains_both_origins_and_conflicting_amounts():
    from dataclasses import replace
    from backend.investigation.discrepancy import Event

    at = '2026-12-18T09:00:00Z'
    a = Event('A', 'assert', 'REFUND', 72000, 'PARTNER_STATEMENT', at, at, covers='r1',
              order_id='o', doc_id='one', reference='tx', line_type='refund')
    b = replace(a, event_id='B', source='REFUND_LEDGER', covers='r2', doc_id='two')
    line = settle(72000, [a, b])['by_cause'][0]
    assert line['line_ids'] == ['r1', 'r2'] and line['line_type'] == 'refund'
    clash = settle(72000, [a, replace(b, amount_vnd=64000)])['conflict_details'][0]
    assert clash['difference_vnd'] == 8000
    assert [(r['line_id'], r['amount_vnd']) for r in clash['records']] == [('r1', 72000), ('r2', 64000)]
