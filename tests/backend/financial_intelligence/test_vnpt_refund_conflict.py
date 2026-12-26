from tests_vnpt import MID, evaluate, flow, render, world


def test_conflicting_provider_refunds_are_unknown_in_either_order(tmp_path):
    tables = render(world())
    refunds = tables['refunds']
    row = next(r for r in refunds if r['merchant_id'] == MID)
    other = dict(row, refund_id=row['refund_id'] + '-Z', amount_vnd=int(row['amount_vnd']) - 1000)
    results = []
    for i, rows in enumerate(([other, *refunds], [*refunds, other])):
        got = flow(evaluate(tmp_path / str(i), tables=dict(tables, refunds=rows)))
        assert got['valid_refund_vnd'] is got['expected_net_vnd'] is None
        assert got['is_complete'] is False and 'REFUND_CONFLICT' in got['reason_codes']
        results.append(got)
    assert results[0] == results[1]
