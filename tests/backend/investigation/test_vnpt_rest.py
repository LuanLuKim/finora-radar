"""A customer may send more than the order costs. Words choose the order, the rest waits for the accountant."""
import pytest

from backend.investigation.grounds import ground_of
from tests.backend.investigation.test_vnpt_link_grounds import K, propose

ONE = [(300 * K, 'AN')]


def test_more_money_pays_the_order_and_the_rest_is_kept_apart(monkeypatch):
    group = propose(monkeypatch, ONE, [(320 * K, 'AN', 'don 1001 gui them tip')], [(1, 1)])
    assert (group['total_vnd'], group['left_vnd'], ground_of(group)) == (320 * K, 20 * K, 'order_code')


def test_the_sender_alone_is_no_reason_when_the_sums_differ(monkeypatch):
    assert ground_of(propose(monkeypatch, ONE, [(320 * K, 'AN', 'Chuyen khoan 24/7')], [(1, 1)])) is None


@pytest.mark.parametrize('orders, credits, pairs', [
    (ONE, [(280 * K, 'AN', 'don 1001')], [(1, 1)]),                                              # short
    ([(300 * K, 'AN'), (320 * K, 'AN')], [(320 * K, 'AN', 'don 1001')], [(1, 1)]),               # another order takes the whole amount
    ([(300 * K, 'AN'), (100 * K, 'AN')], [(450 * K, 'AN', 'don 1001 1002')], [(1, 1), (1, 2)]),  # a rest over two orders
])
def test_other_differences_are_still_refused(monkeypatch, orders, credits, pairs):
    assert propose(monkeypatch, orders, credits, pairs) == 'amounts_differ'


def test_words_are_still_needed(monkeypatch):
    assert propose(monkeypatch, ONE, [(320 * K, 'AN', 'don 1001')], [(1, 1)], quote=False) == 'no_quoted_source'
