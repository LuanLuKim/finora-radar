"""FINORA discrepancy input. CSV converts its cells before applying the same strict JSON contract."""
import csv
import io
import json
from collections.abc import Mapping
from datetime import datetime

TEXT = {'source_system', 'external_case_id', 'channel', 'currency', 'basis', 'as_of'}
NUMBERS = {'external_version', 'expected_amount', 'received_amount'}
REQUIRED = TEXT | NUMBERS
LISTS = {'order_ids', 'evidence_refs'}


def read(raw: Mapping) -> dict:
    if not isinstance(raw, Mapping):
        raise ValueError('Hồ sơ phải là một đối tượng.')
    missing, unknown = REQUIRED - raw.keys(), raw.keys() - REQUIRED - LISTS
    if missing:
        raise ValueError('Thiếu trường ' + ', '.join(sorted(missing)))
    if unknown:
        raise ValueError('Trường không hỗ trợ ' + ', '.join(sorted(map(str, unknown))))
    out = dict(raw)
    for key in TEXT:
        if not isinstance(raw[key], str) or not raw[key].strip() or not raw[key].isprintable():
            raise ValueError(f'{key} phải là chuỗi có nội dung.')
        out[key] = raw[key].strip()
    for key in NUMBERS:
        if type(raw[key]) is not int:
            raise ValueError(f'{key} phải là số nguyên.')
    if out['external_version'] < 1:
        raise ValueError('external_version phải từ 1.')
    if out['currency'] != 'VND':
        raise ValueError('currency chỉ hỗ trợ VND.')
    if out['basis'] not in ('gross', 'net'):
        raise ValueError('basis phải là gross hoặc net.')
    try:
        if datetime.fromisoformat(out['as_of']).tzinfo is None:
            raise ValueError
    except ValueError:
        raise ValueError('as_of phải là ngày giờ ISO có múi giờ.') from None
    for key in LISTS:
        values = raw.get(key, [])
        if not isinstance(values, list) or any(not isinstance(x, str) or not x.strip() for x in values):
            raise ValueError(f'{key} phải là danh sách mã.')
        out[key] = list(values)
    return out


def read_csv(text: str) -> list[dict]:
    if not isinstance(text, str):
        raise ValueError('csv phải là văn bản.')
    rows = csv.reader(io.StringIO(text.removeprefix('\ufeff'), newline=''), strict=True)
    records = []
    try:
        headers = next(rows, [])
        if len(headers) != len(set(headers)):
            raise ValueError('Trùng tên cột CSV.')
        for cells in rows:
            if not cells:
                continue
            if len(cells) != len(headers):
                raise ValueError(f'Dòng {rows.line_num} sai số cột.')
            data = dict(zip(headers, cells))
            for key in NUMBERS & data.keys():
                value = data[key].strip()
                if not value.removeprefix('-').isdecimal():
                    raise ValueError(f'{key} phải là số nguyên.')
                data[key] = int(value)
            for key in LISTS & data.keys():
                try:
                    data[key] = json.loads(data[key]) if data[key] else []
                except ValueError:
                    raise ValueError(f'{key} phải là danh sách JSON.') from None
            records.append(read(data))
    except csv.Error:
        raise ValueError(f'CSV sai định dạng tại dòng {rows.line_num}.') from None
    if not records:
        raise ValueError('CSV chưa có hồ sơ.')
    return records
