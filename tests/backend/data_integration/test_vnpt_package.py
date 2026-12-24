import csv
import json

import pytest
from tests_vnpt import CONFIG, ROOT

from backend.data_integration.profiles import BTC_PROFILE
from scripts.vnpt import build as builder
from scripts.vnpt.exporter import tree_digest
from scripts.vnpt.validate import check_tables, read, validate


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    base = tmp_path_factory.mktemp('var')
    return base, builder.build(44, 'demo', base)


def test_builds_from_an_empty_folder_without_reading_old_data(tmp_path, monkeypatch):
    import builtins, io
    real, seen = io.open, []

    def guard(file, *args, **kw):
        seen.append(str(file))
        return real(file, *args, **kw)
    monkeypatch.setattr(io, 'open', guard)
    monkeypatch.setattr(builtins, 'open', guard)
    builder.build(44, 'demo', tmp_path)
    old = [p for p in seen if 'H4B' in p or ('/datasets/' in p and '/datasets/vnpt/' not in p)]
    assert seen and not old


def test_same_seed_repeats_and_another_seed_differs(built, tmp_path):
    base, target = built
    assert tree_digest(builder.build(44, 'demo', tmp_path / 'a')) == tree_digest(target)
    assert tree_digest(builder.build(45, 'demo', tmp_path / 'b') / 'package') != tree_digest(target / 'package')


def test_package_has_every_file_header_and_digest(built):
    package = built[1] / 'package'
    manifest = json.loads((package / 'data/_manifest.json').read_text(encoding='utf-8'))
    assert len(BTC_PROFILE.collections) == 18 == len(manifest['files'])
    for spec in BTC_PROFILE.collections:
        with (package / spec.file).open(encoding='utf-8-sig', newline='') as stream:
            assert tuple(next(csv.reader(stream))) == spec.column_names
    assert manifest['order_cases'] == len(read(package / 'data/sales_orders.csv'))


@pytest.mark.parametrize('split', builder.SPLITS)
def test_every_split_passes_the_validator(tmp_path, split):
    builder.build(44, split, tmp_path)
    report = validate(44, split, tmp_path)
    assert report['problems'] == [] and len(report['merchants']) >= 2


def corrupt(package, name, change):
    path = package / f'data/{name}.csv'
    rows = read(path)
    change(rows)
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, rows[0], lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


@pytest.mark.parametrize('name, change, text', [
    ('payments', lambda r: r[0].update(order_id='ORD-404'), 'payments'),
    ('payments', lambda r: r[0].update(merchant_id='MCH-952'), 'another merchant'),
    ('settlement_lines', lambda r: r[0].update(amount_vnd='1'), 'does not add up'),
    ('bank_statement', lambda r: r[0].update(balance_after_vnd='1'), 'bank balance'),
])
def test_broken_links_are_found(tmp_path, name, change, text):
    package = builder.build(44, 'demo', tmp_path) / 'package'
    corrupt(package, name, change)
    assert any(text in p for p in check_tables(package)[0])


def test_a_changed_configuration_does_not_overwrite(tmp_path):
    builder.build(44, 'demo', tmp_path)
    other = tmp_path / 'other.json'
    other.write_text(json.dumps({**CONFIG, 'version': '2'}), encoding='utf-8')
    with pytest.raises(ValueError):
        builder.build(44, 'demo', tmp_path, other)


def test_a_folder_of_someone_else_is_left_alone(tmp_path):
    mine = builder.output_root(tmp_path, 44, 'demo')
    mine.mkdir(parents=True)
    (mine / 'notes.txt').write_text('giữ lại', encoding='utf-8')
    with pytest.raises(ValueError):
        builder.build(44, 'demo', tmp_path)
    assert (mine / 'notes.txt').read_text(encoding='utf-8') == 'giữ lại'


def test_missing_split_fails(tmp_path):
    assert validate(44, 'dev', tmp_path)['problems'] and (ROOT / 'datasets/vnpt/demo.json').is_file()
