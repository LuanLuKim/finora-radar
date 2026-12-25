"""Copy an allowlist into an empty folder for submission: no legacy data, no git history, no key.

python -B -m scripts.vnpt.stage --out ../submission
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWED = ('src', 'scripts/vnpt', 'datasets/vnpt', 'docs/vnpt', 'scripts/setup_policy_ocr.py', '.env.example', 'pyproject.toml')
# The last ones build on the old sample package or on files outside the export, so they run in the working repository only.
SKIPPED = ('src/frontend/public/js/data/mock-api', 'scripts/vnpt/check_all.sh', 'scripts/vnpt/finrca_feasibility.py',
           'scripts/vnpt/settled_lot.py', 'scripts/vnpt/lot_bench.py',
           'tests/backend/financial_intelligence/test_vnpt_settled_lot.py', 'tests/backend/financial_intelligence/test_vnpt_witness.py')
# Finora reads these lists at import time. The old store ids are dropped and the stores come from the environment.
EMPTIED = ('src/backend/api/demo-stores.txt', 'src/backend/api/demo-cases.txt')
# test_boundaries.py compares code with the old design documents, so it runs in the working repository only.
TESTS = re.compile(r'(test_vnpt_\w+\.py|tests_vnpt\w*\.py|vnpt-[\w-]+\.test\.mjs)$')
DATA = {'.csv', '.sqlite', '.xlsx', '.jsonl'}
# Row identifiers of the old dataset. Names of the format and of the old project may remain in code comments.
OLD_ROWS = re.compile(r'\bMCH-0\d\d\b|\bORD-0\d{4}\b')


def files() -> list[Path]:
    found = []
    for name in ALLOWED:
        path = ROOT / name
        found += [path] if path.is_file() else [p for p in path.rglob('*') if p.is_file()]
    found += [p for p in (ROOT / 'tests').rglob('*') if p.is_file() and TESTS.search(p.name)]
    found.append(ROOT / 'tests/backend/conftest.py')
    keep = []
    for path in sorted(set(found)):
        name = path.relative_to(ROOT).as_posix()
        if '__pycache__' in name or path.name == '.env' or any(name == s or name.startswith(s + '/') for s in SKIPPED):
            continue
        keep.append(path)
    return keep


def problems(paths: list[Path], root: Path) -> list[str]:
    out = []
    for path in paths:
        name = path.relative_to(root).as_posix()
        if path.suffix in DATA and not name.startswith('datasets/vnpt/'):
            out.append(f'data file: {name}')
        try:
            text = path.read_text(encoding='utf-8-sig')
        except UnicodeDecodeError:
            continue
        if name != 'scripts/vnpt/stage.py' and OLD_ROWS.search(text):
            out.append(f'old row id: {name}')
    return out


def stage(target: Path) -> list[str]:
    target = target.resolve()
    if target.exists() and any(target.iterdir()):
        raise ValueError(f'{target} is not empty')
    for path in files():
        copy = target / path.relative_to(ROOT)
        copy.parent.mkdir(parents=True, exist_ok=True)
        if path.relative_to(ROOT).as_posix() in EMPTIED:
            copy.write_text('', encoding='utf-8')
        else:
            shutil.copyfile(path, copy)
    return problems([p for p in target.rglob('*') if p.is_file()], target)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    try:
        found = stage(parser.parse_args().out)
    except ValueError as error:
        print(f'[stage] {error}', file=sys.stderr)
        return 1
    print('\n'.join(f'[stage] {line}' for line in found) or '[stage] clean')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
