import pytest
from test_vnpt_mei_cases_api import SYNC, attach, full, run
from tests_vnpt_site import site  # noqa: F401


@pytest.mark.parametrize('text, verdict', [
    ('Mã giao dịch,Số tiền\nA2,375.000\nA2,375.000\n', None),
    ('Mã giao dịch,Số tiền,Mã hoàn\nA2,375.000,R1\nA2,375.000,R2\n', 'REVERSED'),
])
def test_repeated_refund_in_file(site, text, verdict):
    case = full(site)
    assert attach(site, case, 'REVERSALS', text, **SYNC)[0] == 200
    assert run(site, case)['result']['verdict'] == verdict
