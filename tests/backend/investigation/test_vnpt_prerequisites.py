from tests_vnpt_mei import CASE, TWO, allocation, world
from backend.investigation.mei import Memory, investigate, LAGGING


def test_missing_prerequisite_keeps_case_open():
    def run(**options):
        return investigate(world(*TWO, allocation('T1','I'), allocation('T2','I')), CASE, Memory(),
                           known={'REVERSALS': LAGGING}, **options)
    base, fast = run(), run(prerequisites_only=True)
    assert fast['cost'] < base['cost']
    assert fast['result']['verdict'] is None
    assert fast['result']['missing'] == base['result']['missing']
    assert run(read_all=True)['steps'] == run(read_all=True, prerequisites_only=True)['steps']
