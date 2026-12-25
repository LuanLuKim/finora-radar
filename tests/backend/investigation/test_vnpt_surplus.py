"""What a large surplus may be for. The records suggest, the customer decides."""
import pytest

from backend.financial_intelligence.context import EngineConfig
from backend.investigation.fallback import _review
from backend.investigation.surplus import explain
from tests.backend.financial_intelligence.test_vnpt_named_transfers import K, shop


def facts(orders, credits, about='O1'):
    return explain(shop(orders, credits), EngineConfig(), {about})


@pytest.mark.parametrize('orders, sent, sign, says', [
    ([(300 * K, 'AN'), (170 * K, 'AN')], 470 * K, 'other_order', 'đơn O2'),
    ([(300 * K, 'AN'), (170 * K, 'BINH')], 470 * K, 'unknown', 'Hỏi khách'),                       # the same sum of somebody else is chance
    ([(300 * K, 'AN'), (170 * K, 'AN'), (170 * K, 'AN')], 470 * K, 'unknown', 'Hỏi khách'),        # two orders fit alike
    ([(300 * K, 'AN')], 3000 * K, 'slipped_zero', 'gõ thừa số 0'),
    ([(300 * K, 'AN')], 400 * K, 'unknown', 'tiền tip hay chuyển nhầm')])
def test_a_large_surplus_is_explained_only_by_a_sign_in_the_records(orders, sent, sign, says):
    (fact,) = facts(orders, [(sent, 'AN', 'DH1001')])
    assert fact['sign'] == sign and fact['amount_vnd'] == sent - 300 * K and says in _review(fact)['effect']


def test_the_order_the_rest_may_be_for_shows_it_too():
    orders, credits = [(300 * K, 'AN'), (170 * K, 'AN'), (90 * K, 'AN')], [(470 * K, 'AN', 'DH1001')]
    assert facts(orders, credits, 'O2')[0]['order'] == 'O1' and facts(orders, credits, 'O3') == []


def test_a_small_surplus_asks_nobody():
    assert facts([(300 * K, 'AN')], [(320 * K, 'AN', 'DH1001')]) == []
