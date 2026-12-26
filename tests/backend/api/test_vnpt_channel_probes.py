"""Observed evidence must not supply the oracle."""
from copy import deepcopy


def test_probe_inventory_and_separation():
    from scripts.vnpt.channel_probes import scenarios, run
    inputs, truth = scenarios(3825)
    assert set(inputs) == set(truth)
    assert len([k for k in inputs if k.startswith('variant-')]) == 29
    assert inputs != scenarios(3826)[0]
    original = deepcopy(inputs)
    observed = run(inputs)
    assert inputs == original
    assert set(observed) == set(truth)
    assert observed['split']['bank'] == truth['split']['bank']
    assert observed['no_reference']['bank'] == truth['no_reference']['bank']
    assert observed['reversed']['bank'] == truth['reversed']['bank']
    assert observed['variant-21']['captured'] == truth['variant-21']['captured']
    assert observed['variant-24']['refunded'] == truth['variant-24']['refunded']
    assert observed['variant-25']['bank'] == {}
    assert observed['variant-26']['bank'] == {}
    assert observed['variant-29']['bank'] == truth['variant-29']['bank']
    assert observed['split']['bank'] == observed['split_reverse']['bank']
    assert all(v['cases_sent'] is None for v in observed.values())
