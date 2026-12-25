"""Transfers that write out their order codes: matched when code and sum agree, left open when they disagree."""
from datetime import date, datetime, timedelta, timezone
from dataclasses import replace

import pytest

from backend.data_integration.models import Record, SourceRef
from backend.data_integration.normalization import extract_tokens
from backend.financial_intelligence.context import EngineConfig
from backend.financial_intelligence.matching import build_index
from backend.financial_intelligence.named_transfers import small_surplus

K, DAY = 1000, datetime(2026, 12, 10, 9, tzinfo=timezone(timedelta(hours=7)))


class Snapshot:
    merchant_id = 'M1'

    def __init__(self, **tables):
        self.tables = tables

    def records(self, name):
        return self.tables.get(name, ())


def row(table, key, tokens=(), **fields):
    return Record(table, key, 'M1', fields, SourceRef('test', table, key, 'M1', '', '', ''), tokens=tokens)


def shop(orders, credits, config=EngineConfig()):
    """orders: (amount, payer, status). credits: (amount, sender, text). Order n has the code DH100n."""
    sales = [row('sales_orders', f'O{i}', channel_order_ref=f'DH100{i}', fulfillment_status=o[2] if len(o) > 2 else 'delivered')
             for i, o in enumerate(orders, 1)]
    pays = [row('payments', f'P{i}', order_id=f'O{i}', provider_order_ref=f'DH100{i}', method_code='TRANSFER', status='pending',
                amount_vnd=o[0], payer_name=o[1], initiated_at=DAY) for i, o in enumerate(orders, 1)]
    bank = [row('bank_statement', f'B{i}', extract_tokens(text), amount_vnd=amount, counterparty=sender, description=text,
                booking_date=date(2026, 12, 10)) for i, (amount, sender, text) in enumerate(credits, 1)]
    return build_index(Snapshot(sales_orders=sales, payments=pays, bank_statement=bank), frozenset(), config)


def booked(ix):
    return {(a.source.key, a.target and a.target.key): a.amount_vnd for a in ix.allocations}


def test_one_transfer_pays_the_two_orders_it_names():
    ix = shop([(300 * K, 'AN'), (200 * K, 'AN')], [(500 * K, 'AN', 'tt dh1001 va DH1002')])
    assert booked(ix) == {('B1', 'O1'): 300 * K, ('B1', 'O2'): 200 * K} and ix.paid_by() == {'P1': 'B1', 'P2': 'B1'}


def test_two_transfers_pay_the_order_they_both_name():
    assert booked(shop([(300 * K, 'AN')], [(100 * K, 'AN', 'DH1001 dot 1'), (200 * K, 'AN', 'DH1001 con lai')])) == {
        ('B1', 'O1'): 100 * K, ('B2', 'O1'): 200 * K}


def test_somebody_else_may_pay_when_code_and_sum_agree():
    assert booked(shop([(300 * K, 'AN')], [(300 * K, 'BINH', 'tra ho DH1001')])) == {('B1', 'O1'): 300 * K}


def test_the_surplus_stays_unapplied_and_the_order_is_paid():
    ix = shop([(300 * K, 'AN')], [(320 * K, 'AN', 'DH1001 gui them tip')])
    assert booked(ix) == {('B1', 'O1'): 300 * K, ('B1', None): 20 * K} and ix.surplus == {'B1': 20 * K}
    assert sum(b.get('amount_vnd') for b in ix.transfers_by_order['O1']) == 300 * K


@pytest.mark.parametrize('orders, credits', [
    ([(300 * K, 'AN')], [(280 * K, 'AN', 'DH1001')]),                                               # short
    ([(300 * K, 'AN')], [(300 * K, 'AN', 'DH1001'), (300 * K, 'AN', 'DH1001')]),                     # sent twice
    ([(300 * K, 'AN'), (200 * K, 'AN')], [(520 * K, 'AN', 'DH1001 DH1002')]),                       # a surplus over two orders
    ([(300 * K, 'AN'), (400 * K, 'AN')], [(400 * K, 'AN', 'DH1001')]),                              # the amount is that of another order
    ([(300 * K, 'AN'), (300 * K, 'BINH')], [(300 * K, 'BINH', 'DH1001')]),                          # the sender owes the same on his own
    ([(300 * K, 'AN'), (150 * K, 'BINH'), (250 * K, 'BINH')], [(400 * K, 'BINH', 'DH1001')]),       # the sum of two others
    ([(300 * K, 'AN', 'cancelled')], [(320 * K, 'AN', 'DH1001')]),
])
def test_code_and_amount_that_disagree_wait_for_a_person(orders, credits):
    assert all(target is None for _, target in booked(shop(orders, credits)))


def test_an_amount_never_overrules_the_code_in_the_text():
    ix = shop([(300 * K, 'AN'), (400 * K, 'AN')], [(400 * K, 'AN', 'DH1001')])
    assert any('names another order' in a.discriminator for a in ix.ambiguities)


def test_a_text_without_a_code_and_the_switch_keep_the_old_rule():
    orders, plain = [(300 * K, 'AN'), (200 * K, 'AN')], [(500 * K, 'AN', 'chuyen tien')]
    assert booked(shop(orders, plain)) == {('B1', None): 500 * K}
    assert booked(shop(orders, [(500 * K, 'AN', 'DH1001 DH1002')], replace(EngineConfig(), named_transfers=False))) == {('B1', None): 500 * K}


def test_the_tighter_surplus_limit_decides():
    config = EngineConfig()
    assert small_surplus(config, 900 * K, 50 * K) and not small_surplus(config, 900 * K, 51 * K) and not small_surplus(config, 100 * K, 20 * K)
