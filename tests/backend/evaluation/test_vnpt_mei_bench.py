"""A small run of the complaint measurement: every method answers the same cases under the same standard of proof."""
from scripts.vnpt import mei_bench


def test_every_method_is_scored_on_the_same_cases():
    out = mei_bench.measure(range(1), count=60, workers=2, sizes=(0,))
    for world, table in out['worlds'].items():
        assert {r['cases'] for r in table.values()} == {60}, world
        for name, r in table.items():
            assert r['correct'] + r['wrong'] + r['open'] == 60, (world, name)
    main = out['worlds']['theo_cong']
    assert main['mei_da_hoc']['read_cost'] < main['doc_tat_ca']['read_cost']
    assert out['source'] == 'synthetic' and out['limits']
