"""Answers stay outside every place the application can read."""
import ast
import json

from tests_vnpt import AS_OF, ROOT

from scripts.vnpt import build as builder
from scripts.vnpt.evaluate import evaluate
from scripts.vnpt.validate import LABEL_WORDS


def test_labels_live_outside_the_dataset_and_leave_no_trace(tmp_path):
    target = builder.build(44, 'holdout', tmp_path)
    labels = builder.label_root(tmp_path, 44, 'holdout')
    assert labels.is_dir() and not labels.is_relative_to(target)
    assert not [p for p in target.rglob('*') if p.is_file() and LABEL_WORDS.search(p.read_text(encoding='utf-8-sig'))]


def test_the_application_never_names_the_label_folder():
    for path in [*(ROOT / 'src').rglob('*.py'), *(ROOT / 'src/frontend/public/js').rglob('*.js')]:
        text = path.read_text(encoding='utf-8-sig')
        assert 'vnpt-private' not in text and 'scripts.vnpt' not in text, path


def test_the_oracle_does_not_import_the_product():
    for name in ('oracle', 'population', 'injectors'):
        tree = ast.parse((ROOT / f'scripts/vnpt/{name}.py').read_text(encoding='utf-8'))
        names = [n.module or '' for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)] + [
            a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        assert not [n for n in names if n.startswith('backend')]


def test_changing_the_labels_changes_the_score_not_the_prediction(tmp_path):
    builder.build(44, 'holdout', tmp_path)
    first = evaluate(44, 'holdout', tmp_path)
    path = builder.label_root(tmp_path, 44, 'holdout') / 'cashflow.json'
    body = json.loads(path.read_text(encoding='utf-8'))
    body['MCH-971']['pending_vnd'] += 1
    path.write_text(json.dumps(body), encoding='utf-8')
    second = evaluate(44, 'holdout', tmp_path)
    assert first['predictions_digest'] == second['predictions_digest']
    assert first['h1']['cashflow_fields_correct'] == second['h1']['cashflow_fields_correct'] + 1


def test_rows_from_the_future_are_not_in_the_dataset(tmp_path):
    from datetime import datetime
    context = builder.build(44, 'demo', tmp_path) / 'context/reference_events.jsonl'
    rows = [json.loads(line) for line in context.read_text(encoding='utf-8').splitlines()]
    from backend.financial_intelligence.change_impact import RefRow, build_index
    index = build_index([RefRow.from_dict(r) for r in rows if r['merchant_id'] == 'MCH-951'], AS_OF)
    late = {r['row_id'] for r in rows if datetime.fromisoformat(r['available_at']) > AS_OF}
    assert late and not late & set(index.rows)
