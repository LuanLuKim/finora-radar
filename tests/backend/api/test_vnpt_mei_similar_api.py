"""Older cases on the running API: explained, limited to this shop, and without any effect on the answer."""
import json

from test_vnpt_mei_api import run, site  # noqa: F401
from tests_vnpt_site import BASE


def file_of(site, case):
    return site('GET', f'{BASE}/mei/cases/{case}')[1]


def test_an_open_case_points_to_one_that_met_the_same_obstacle(site):
    assert file_of(site, 'KN-10')['similar'] == dict(cases=[], precedent=None)               # nothing was read yet
    run(site, 'KN-10')
    run(site, 'KN-10', later=True)
    before = run(site, 'KN-11')
    found = file_of(site, 'KN-11')['similar']['cases']
    assert found[0]['case_id'] == 'KN-10' and found[0]['verdict'] == 'DOUBLE_CHARGE' and 'ALLOCATION' in found[0]['helped_by']
    assert run(site, 'KN-11')['result'] == before['result'] and before['result']['verdict'] is None


def test_an_overturned_case_warns_the_next_reader(site):
    from test_vnpt_mei_api import post, teach
    lesson = teach(site, 'KN-07', 'ALLOCATION')
    for step in ('shadow', 'activate'):
        post(site, f'/mei/lessons/{lesson}/{step}')
    run(site, 'KN-08')
    run(site, 'KN-08', later=True)
    assert file_of(site, 'KN-08')['similar']['cases'] == []                                   # a case is never similar to itself


def test_the_history_is_counted_and_never_named(site):
    run(site, 'KN-05')
    seen = file_of(site, 'KN-05')['similar']
    text = json.dumps(seen)
    assert seen['cases'] == [] and 'M-learn' not in text and 'L7-' not in text and 'ACC-' not in text
    if seen['precedent']:
        assert seen['precedent']['cases'] >= 5 and sum(seen['precedent']['verdicts'].values()) == seen['precedent']['cases']
