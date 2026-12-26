from test_vnpt_discrepancy_api import SCOPED, REVIEWER, post_dx
from test_vnpt_discrepancy_bank import CREDIT, bank
from tests_vnpt_site import site  # noqa: F401


def test_rejection_does_not_authorize_restoring_withdrawn_credit(site):
    path = '/' + post_dx(site, SCOPED)['case_id']
    first = post_dx(site, bank(CREDIT), path + '/documents')
    post_dx(site, dict(decision='reject', version_no=first['version_no'], note='Cần so lại bản gốc'),
            path + '/decision', who=REVIEWER)
    cleared = post_dx(site, bank(), path + '/documents')
    replay = post_dx(site, bank(CREDIT), path + '/documents')
    assert replay['result']['paid_later_vnd'] == 0
    assert replay['result'] == cleared['result'] and replay['existing']
