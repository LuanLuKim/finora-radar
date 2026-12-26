from backend.investigation.discrepancy import settle
from backend.investigation.discrepancy_next import next_sources


def test_shared_read_through_revision_and_wait_limits():
    result = settle(401, [])
    opts = dict(allowed={'BANK', 'PARTNER_ADJUSTMENTS', 'BOOKS'}, mandatory={'BANK'},
                available_at={'BANK':'2026-12-28T09:00:00+07:00'}, now='2026-12-28T08:00:00+07:00',
                revisions={'PARTNER_ADJUSTMENTS':3}, read_versions={'PARTNER_ADJUSTMENTS':3})
    plan = next_sources(result, {}, 3, **opts)
    assert plan['next']['evidence_id'] == 'BOOKS' and plan['waiting'][0]['source'] == 'BANK'
    assert plan['restricted_exists'] and 'PARTNER_ADJUSTMENTS' in plan['seen']
    opts['now'] = '2026-12-28T02:00:00Z'
    opts['revisions']['PARTNER_ADJUSTMENTS'] = 4
    assert next_sources(result, {}, 3, **opts)['next']['evidence_id'] == 'BANK'
    assert next_sources(result, {}, 1, **opts)['stop_reason'] == 'BUDGET_EXHAUSTED'
    assert next_sources(settle(0, []), {}, 3, **opts)['next']['evidence_id'] == 'BANK'


def test_control_orders_statistics_never_change_amount():
    result = settle(700, [])
    fixed = ['BOOKS','BANK','REFUND_LEDGER','PARTNER_ADJUSTMENTS','COD_STATEMENT']
    for strategy, expected in [('fixed','BOOKS'),('cheapest','REFUND_LEDGER'),('value','PARTNER_ADJUSTMENTS')]:
        plan = next_sources(result, {}, 4, strategy=strategy, order=fixed)
        assert plan['next']['evidence_id'] == expected
        assert plan['question']['amount_vnd'] == 700
    stats = {'PARTNER_ADJUSTMENTS': (0,20), 'REFUND_LEDGER': (20,20)}
    plan = next_sources(result, {}, 4, reliability=stats)
    assert plan['next']['evidence_id'] == 'REFUND_LEDGER'
    assert plan['question']['amount_vnd'] == 700
