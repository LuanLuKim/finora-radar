"""Compare the finished logs with the logs taken before any change. Failures are matched by test id."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

LINE = re.compile(r'^(FAILED|ERROR) (\S+)', re.MULTILINE)
SUMMARY = re.compile(r'^(?:=+ )?((?:\d+ \w+(?:, )?)+) in [\d.]+s', re.MULTILINE)


def load(folder: Path) -> tuple[set[str], dict[str, str]]:
    failed, lines = set(), {}
    for path in sorted(folder.glob('py-*.txt')):
        if path.name == 'py-vnpt.txt':
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        failed |= {match[2] for match in LINE.finditer(text)}
        found = SUMMARY.findall(text)
        lines[path.name] = found[-1] if found else 'KHÔNG CÓ KẾT QUẢ'
    return failed, lines


def main(before: Path, after: Path) -> int:
    old, _ = load(before)
    now, lines = load(after)
    new, own = sorted(now - old), (after / 'py-vnpt.txt').read_text(encoding='utf-8', errors='replace')
    ours, summary = [m[2] for m in LINE.finditer(own)], SUMMARY.findall(own)
    status = dict(line.split('=', 1) for line in (after / 'status.txt').read_text(encoding='utf-8').split())
    broken = [k for k, v in lines.items() if v.startswith('KHÔNG')]
    steps = [k for k, v in status.items() if v != '0' and not k.startswith('py-')]
    ok = not (new or ours or broken or steps) and bool(summary)
    out = ['# Kết quả kiểm tra Finora Radar', '', f"**{'ĐẠT' if ok else 'CẦN XEM LẠI'}**", '',
           f"- Test mới: {summary[-1] if summary else 'không có kết quả'}",
           f'- Test Finora cũ: {len(now)} lỗi, trong đó {len(new)} lỗi mới so với trước khi sửa ({len(old)} lỗi có sẵn)', '']
    for title, rows in (('Lỗi mới ở test cũ', new), ('Lỗi ở test mới', ours), ('Bước không đạt', steps),
                        ('Nhánh không có kết quả', broken)):
        if rows:
            out += [f'## {title}', '', *[f'- `{row}`' for row in rows], '']
    out += ['## Từng bước (0 là đạt)', '', '| Bước | Mã thoát |', '|---|---|', *[f'| {k} | {v} |' for k, v in status.items()],
            '', 'Mã 1 của các nhánh `py-` cũ là bình thường vì có lỗi sẵn do thiếu dữ liệu Hack4Biz.', '',
            '| Nhánh | Kết quả |', '|---|---|', *[f'| {k} | {v} |' for k, v in lines.items()], '']
    metrics = after / 'metrics.json'
    if metrics.is_file():
        m = json.loads(metrics.read_text(encoding='utf-8'))
        part = lambda r: f"{r['numerator']}/{r['denominator']}"
        h1, h2, h3, h4 = (m[k] for k in ('h1', 'h2', 'h3', 'h4'))
        out += ['## Đo trên holdout (dữ liệu mô phỏng)', '',
                f"- H1: {h1['cashflow_fields_correct']}/{h1['cashflow_fields_total']} trường đúng, sai số {h1['error_vnd']} đ, đóng nhầm {part(h1['closed_wrongly'])}",
                f"- H2: đúng {part(h2['ranked']['correct'])} với {h2['ranked']['cost_units']} đơn vị, thứ tự cố định đúng {part(h2['fixed_order']['correct'])} với {h2['fixed_order']['cost_units']}",
                f"- H3: tìm được {part(h3['recall'])} đơn đổi, đọc {h3['rows_read']} dòng so với {h3['full_scan_rows_read']} khi tính toàn bộ",
                f"- H4: chặn {part(h4['mutants_found'])} luật lỗi, chặn nhầm {part(h4['valid_rules_blocked'])} luật đúng", '']
    text = '\n'.join(out)
    (after / 'REPORT.md').write_text(text, encoding='utf-8')
    (after.parent / 'REPORT.md').write_text(text + f'\nLog chi tiết: `{after.name}/`\n', encoding='utf-8')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
