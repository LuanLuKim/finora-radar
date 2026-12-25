"""Order codes in the text a bank really prints: glued, split, wrapped, numbers alone. Cut and mistyped codes are not guessed."""
import time

import pytest

from backend.financial_intelligence.order_codes import CodeReader
from tests.backend.financial_intelligence.test_vnpt_named_transfers import K, booked, shop

READER = CodeReader({'DH1001': 'A', 'DH1002': 'B', 'ORD-002823': 'C', 'HD2512-0012': 'D', 'K7A2B034': 'E', 'DH100': 'F', 'NH4455': 'G'})


@pytest.mark.parametrize('text, orders', [
    ('MBVCB.5123456789.DH1001.CT tu 0123 NGUYEN VAN A toi 0456', 'A'), ('DH1001FT25359123456', 'A'), ('CKDH1001', 'A'), ('dh1001thanhtoan', 'A'),
    ('DH 1001', 'A'), ('DH-1001', 'A'), ('Đơn DH1001 và DH1002', 'AB'), ('ttDH1001DH1002nhe', 'AB'),
    ('ORD-002823', 'C'), ('ord002823', 'C'), ('ORD 002823', 'C'), ('DONORD-002823thanhtoan', 'C'), ('CKHD2512-0012 dot 1', 'D'), ('CKK7A2B034', 'E'),
])
def test_a_whole_code_is_read_however_it_is_wrapped(text, orders):
    assert READER.read(text).orders == set(orders)


@pytest.mark.parametrize('text', ['DH10015', 'DH1001-2', 'DH1001A', 'DH1009', 'DH 10', 'manh 4455 le loi', 'chuyen tien', '', None, 'stk 0910017700'])
def test_another_mark_is_not_the_code(text):
    assert not READER.read(text).orders


def test_a_number_alone_or_a_code_that_may_be_cut_is_only_a_hint():
    assert READER.read('tt don 1001').hints == {'A'} and not READER.read('tt don 1001').orders
    assert READER.read('thanh toan DH100').hints == {'F'} and READER.read('DH100 thanh toan').orders == {'F'}


def test_a_shop_that_writes_a_hash_is_read_with_the_hash():
    reader = CodeReader({'#1088': 'A', '#1089': 'B'})
    assert reader.read('don #1088, #1089').orders == {'A', 'B'} and reader.read('don 1088').hints == {'A'}


def test_two_orders_that_differ_only_by_a_dash_are_not_told_apart():
    assert not CodeReader({'DH-1001': 'A', 'DH1001': 'B'}).read('DH1001').orders


def test_a_number_alone_needs_the_exact_sum_and_nobody_else_waiting_for_it():
    assert booked(shop([(300 * K, 'AN')], [(300 * K, 'BINH', 'tra don 1001')])) == {('B1', 'O1'): 300 * K}
    assert booked(shop([(300 * K, 'AN')], [(320 * K, 'AN', 'tra don 1001')])) == {('B1', None): 320 * K}
    assert booked(shop([(300 * K, 'AN'), (300 * K, 'CHI')], [(300 * K, 'BINH', 'tra don 1001')])) == {('B1', None): 300 * K}


def test_reading_stays_quick_for_a_large_shop():
    reader, began = CodeReader({f'DH{i}': str(i) for i in range(10_000, 40_000)}), time.monotonic()
    for i in range(5_000):
        reader.read(f'MBVCB.5123456789.DH{10_000 + i}.CT tu 0123456 NGUYEN VAN A toi 0456')
    assert time.monotonic() - began < 5
