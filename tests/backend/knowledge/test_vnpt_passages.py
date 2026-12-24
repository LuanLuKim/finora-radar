"""Finding a clause: only what this reader may see and what was in force on the day asked about."""
import json
from datetime import date
from pathlib import Path

from backend.knowledge import passages

ALL = json.loads((Path(__file__).resolve().parents[3] / 'datasets/vnpt/policy-passages.json').read_text(encoding='utf-8'))
DAY = date(2026, 11, 18)


def ids(query, on=DAY, partner='P01', merchant='M1', rows=ALL):
    return [p['passage_id'] for p in passages.search(rows, query, on=on, partner_id=partner, merchant_id=merchant)]


def test_the_clause_on_the_deadline_is_among_the_first_with_or_without_accents():
    # Word search ranks a loose question only roughly. The deadline itself never depends on this order.
    assert 'TT15-D6-K3C' in ids('thời hạn xử lý khiếu nại bao nhiêu ngày làm việc')[:3]
    assert ids('thoi han xu ly khieu nai bao nhieu ngay lam viec') == ids('thời hạn xử lý khiếu nại bao nhiêu ngày làm việc')


def test_the_text_is_returned_as_written():
    found = passages.search(ALL, 'không quá 30 ngày làm việc', on=DAY, partner_id='P01', merchant_id='M1')[0]
    assert 'không quá 30 ngày làm việc kể từ ngày tiếp nhận được yêu cầu khiếu nại' in found['text'] and found['where'] == 'Điều 6 khoản 3 điểm c'


def test_a_replaced_notice_is_found_only_for_its_own_time():
    assert 'P01-TB2-1' in ids('bảng phân bổ kỳ mới') and 'P01-TB1-1' not in ids('bảng phân bổ kỳ mới')
    old = ids('bảng phân bổ kỳ mới', on=date(2026, 8, 31))
    assert 'P01-TB1-1' in old and 'P01-TB2-1' not in old


def test_another_partner_or_shop_is_never_shown():
    assert 'P02-TB1-1' not in ids('sổ giao dịch cập nhật chậm', partner='P01')
    private = [dict(ALL[-1], passage_id='X', partner_id=None, merchant_id='M2')]
    assert ids('bảng phân bổ', rows=private) == [] and ids('bảng phân bổ', merchant='M2', rows=private) == ['X']


def test_no_match_and_odd_input_give_nothing():
    for query in ('', '   ', '"*)( OR NEAR', 'zzz qqq'):
        assert ids(query) == []


def test_real_law_and_simulated_notices_are_labelled():
    assert all(p['synthetic'] is (p['kind'] != 'LAW') for p in ALL)
    assert all(p['source_url'] for p in ALL if p['kind'] == 'LAW')
