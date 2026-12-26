"""Controls for the paired comparison. Mutations should fail independently of the matcher."""
import copy

def test_benchmark_is_paired_and_conservative():
    from scripts.vnpt.reconciliation_bench import controls, benchmark
    groups = controls(120)
    assert groups == controls(120) and groups != controls(121)
    assert len({g['inputs']['shop_id'] for g in groups}) == 2
    untouched = copy.deepcopy(groups)
    results = benchmark(groups, measure=False)
    assert untouched == groups
    assert len({m['obligations'] for m in results.values()})==1
    assert results['S01']['investigate'] is None
    assert results['S01']['wait_overdue'] is None
    counts = [results[str(n)]['fully_matched_correct'] for n in range(4)]
    assert all(y>x for x,y in zip(counts,counts[1:]))
    final = results['3']
    assert final['fully_matched_correct'] == final['matchable'] > 0
    assert final['wrong_links']==final['double_spent']==final['missed_gap']==0
    assert final['wait'] > 0 and final['wait_overdue']==0 and final['missing_source']>0
    assert final['investigate']==final['investigate_keys']>0
    assert final['no_answer'] > 0 and final['no_answer_attached']==0
    assert sum(final['reasons'].values()) == final['obligations']


def test_meter_detects_one_dong_and_duplicate_link():
    from scripts.vnpt.reconciliation_bench import controls, evaluate, score
    group = controls(120)[0]
    result = evaluate('3',group['inputs'])
    row = next(p for p in result['packets'] if p['disposition']=='matched' and p['allocated_vnd']>0)
    item = next(e for e in row['evidence'] if e.get('allocated_vnd',0)>0)
    item['allocated_vnd'] += 1
    assert score(group,result)['wrong_links'] > 0
    item['allocated_vnd'] -= 1
    row['evidence'].append(item)
    assert score(group,result)['double_spent'] > 0


def test_meter_checks_open_vnd_even_when_escalated():
    from scripts.vnpt.reconciliation_bench import controls, evaluate, score
    group = controls(184)[0]
    result = evaluate('3',group['inputs'])
    p = next(row for row in result['packets'] if row['open_vnd']==1)
    p['open_vnd'] = 0
    assert score(group,result)['wrong_money']==1
    assert score(group,result)['missed_gap']==1
