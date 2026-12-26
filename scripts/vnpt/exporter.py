"""Write source tables as the 18-file package Finora ingests, plus the context kept beside it."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from backend.data_integration.profiles import BTC_PROFILE


def write_package(target: Path, tables: dict[str, list[dict]]) -> dict:
    files, known = {}, {spec.name for spec in BTC_PROFILE.collections}
    if set(tables) - known:
        raise ValueError(f'unknown tables: {sorted(set(tables) - known)}')
    for spec in BTC_PROFILE.collections:
        path, rows = target / spec.file, tables.get(spec.name, [])
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('w', encoding='utf-8-sig', newline='') as stream:
            columns = spec.export_columns(rows)
            writer = csv.DictWriter(stream, columns, lineterminator='\n', restval='')
            writer.writeheader()
            writer.writerows(rows)
        files[spec.file] = dict(rows=len(rows), md5=hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest())
    body = dict(order_cases=len(tables['sales_orders']), files=files)
    write_json(target / BTC_PROFILE.manifest_file, body)
    return body


def write_json(path: Path, body) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8', newline='\n')


def write_jsonl(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n' for row in rows),
                    encoding='utf-8', newline='\n')


def package_digest(package: Path) -> str:
    return hashlib.sha256((package / BTC_PROFILE.manifest_file).read_bytes()).hexdigest()


def tree_digest(root: Path) -> str:
    out = hashlib.sha256()
    for path in sorted(p for p in root.rglob('*') if p.is_file()):
        out.update(path.relative_to(root).as_posix().encode() + b'\0' + hashlib.sha256(path.read_bytes()).digest())
    return out.hexdigest()
