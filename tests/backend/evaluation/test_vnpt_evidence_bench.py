"""The bench stays independent of the product and small enough to run with the tests."""
import ast

from tests_vnpt import ROOT

from scripts.vnpt.evidence_bench import measure
from scripts.vnpt.real_orders import report


def test_the_answers_do_not_import_the_product():
    tree = ast.parse((ROOT / 'scripts/vnpt/evidence_faults.py').read_text(encoding='utf-8'))
    names = [n.module or '' for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert names and not [n for n in names if n.startswith('backend')]


def test_one_seed_agrees_with_the_independent_answers():
    out = measure([101], ('holdout',), workers=1)
    h5, h6, h7 = out['h5'], out['h6'], out['h7']
    assert h5['equal_full_scan'] == h5['updates'] and h5['must_move_found'] == h5['must_move'] > 0
    assert h6['status_right'] == h6['orders'] and not h6.get('radar_amount_wrong') and h6['psp_file_received_wrong'] > 0
    assert h7['figures_right'] == h7['figures'] and h7['changed_right'] == h7['scenarios']


def test_a_lost_gateway_row_is_held_not_paired_with_a_neighbour():
    orders = [dict(invoice=str(n), at=f'2026-01-{1 + n % 20:02d}T10:00:00', amount_vnd='50000') for n in range(200)]
    first, second = report(orders)['runs']
    assert first['methods']['radar'] == dict(right=200, wrong=0, held=0)
    assert second['gateway_rows'] < 200 and second['methods']['radar'] == dict(right=second['gateway_rows'], wrong=0, held=200 - second['gateway_rows'])
    assert second['methods']['amount_day_first']['wrong'] > 0
