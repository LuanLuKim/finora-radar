from test_vnpt_mei_api import run
from test_vnpt_mei_batch_api import batch
from test_vnpt_mei_cases_api import file_of
from tests_vnpt_site import site  # noqa: F401


def test_batch_and_single_are_replayable(site):
    cases = ['KN-02', 'KN-04', 'KN-05']
    batch(site, cases=cases)
    for cid in cases:
        single = run(site, cid)
        view = file_of(site, cid, '?replay=1')
        together = view['runs'][0]
        assert together['options']['prerequisites_only'] is True
        assert single['options']['prerequisites_only'] is False
        assert view['replay']['same'] and file_of(site, cid, '?replay=2')['replay']['same']
        for key in ('verdict', 'missing', 'review_refund_vnd'):
            assert single['result'][key] == together['result'][key]
