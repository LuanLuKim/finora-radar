"""Replay the public examples using a live HTTP server and an isolated SQLite store."""
import json
import os
from pathlib import Path

import pytest
from tests_vnpt import ROOT
from tests_vnpt_site import site  # noqa: F401

SAMPLES = ROOT / 'datasets/vnpt/public-cases'
pytestmark = pytest.mark.skipif(not SAMPLES.is_dir(), reason='Public examples are outside the submission')


def test_bank_sample_both_stages(site):
    from tests_vnpt_discrepancy_samples import replay

    steps = list(replay(site, SAMPLES / 'C7-M1'))
    assert [step['file']['result']['unexplained_vnd'] for step in steps] == [300000, 200000]
    assert steps[1]['file']['result']['payments'][0]['covers'] == 'FT79646639'


@pytest.mark.parametrize('folder', sorted(p.parent for p in SAMPLES.glob('*/expected.json')), ids=lambda p: getattr(p, "name", None))
def test_public_grading(site, folder):
    from tests_vnpt_discrepancy_samples import replay, grade

    # Replay is complete before the oracle is opened.
    steps = list(replay(site, folder))
    expected = json.loads((folder / 'expected.json').read_text())
    report = grade(steps, expected)
    if output := os.environ.get('FINORA_SAMPLE_REPORT_DIR'):
        (Path(output) / (folder.name + '.json')).write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False))
    assert set(report['moc']) == set(expected['moc'])
    for name, fields in report['moc'].items():
        assert set(expected['cham']) <= fields.keys()
        for key, row in fields.items():
            if row['ket_qua'] == 'chưa có':
                assert key == 'phi_lech' and not report['dat']
            else:
                assert row['ket_qua'] == 'đạt', (name, key, row)


def test_missing_question_is_different_from_explicit_null():
    from tests_vnpt_discrepancy_samples import compare

    assert compare('hoi', {}, None)['ket_qua'] == 'chưa có'
    assert compare('hoi', {'hoi': None}, None)['ket_qua'] == 'đạt'
    assert compare('hoi', {'hoi': {'ai': 'A', 'so_tien': 1}},
                   {'ai': 'A', 'so_tien': 1, 'cho_den': 'mai'})['ket_qua'] == 'chưa có'
    assert compare('khac', {}, [])['ket_qua'] == 'chưa có'
    pair = dict(ma_dong=['a', 'b'], so_tien=[1, 2])
    swapped = dict(ma_dong=['b', 'a'], so_tien=[1, 2])
    assert compare('mau_thuan', {'mau_thuan': swapped}, pair)['ket_qua'] == 'sai'
