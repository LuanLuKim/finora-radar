"""Render a private, immutable case snapshot without writing to disk."""
import base64
from html import escape
from io import BytesIO
import json
import re
from textwrap import wrap
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.page import PageMargins

from .view_model import vnd


def _workbook(key, sections):
    book = Workbook()
    book.remove(book.active)
    book.calculation.calcMode = 'autoNoTable'
    book.calculation.iterate = True
    book.calculation.iterateCount, book.calculation.iterateDelta = 100, 0.001
    ink, line = '184B3D', 'B6CFC3'
    for title, headers, widths, rows in sections:
        page = book.create_sheet(title)
        page.sheet_view.showGridLines = False
        page.column_dimensions['A'].width = 2.8
        page.page_setup.orientation = 'landscape'
        page.sheet_properties.pageSetUpPr.fitToPage = True
        page.page_setup.fitToWidth, page.page_setup.fitToHeight = 1, 0
        page.page_margins = PageMargins(left=.25, right=.25, top=.25, bottom=.25)
        page.freeze_panes = 'C6'
        page.print_title_rows = '1:5'
        page['B2'] = f'Finora   /   {key}'
        page['B2'].font = Font(name='Calibri', size=14, bold=True, color=ink)
        page['B3'] = title
        page['B3'].font = Font(name='Calibri', size=10, color=ink)
        page.row_dimensions[2].height = 22
        for col, width in enumerate(widths, 2):
            page.column_dimensions[get_column_letter(col)].width = width
            page.cell(2, col).border = Border(bottom=Side(style='thin', color=line))
        if not rows:
            rows = [['Chưa ghi nhận']]
        for index, values in enumerate([headers, *rows], 5):
            lines = 1
            for col, value in enumerate(values, 2):
                cell = page.cell(index, col)
                number = isinstance(value, int)
                if number:
                    cell.value = value
                    cell.number_format = '#,##0" ₫";[Red](#,##0" ₫");0" ₫"'
                else:
                    text = ILLEGAL_CHARACTERS_RE.sub('', str(value if value is not None else '—'))
                    cell.value = text
                    # All free text, including a draft beginning with '=', is a literal string.
                    cell.data_type = 's'
                    width = max(6, int(widths[col - 2] * .86))
                    lines = max(lines, sum(max(1, len(wrap(line, width))) for line in text.splitlines()))
                cell.alignment = Alignment(horizontal='center' if index == 5 else 'right' if number else 'left',
                                           vertical='center', wrap_text=True)
                cell.font = Font(name='Calibri', size=10, bold=index == 5 or col == 2,
                                 color='FFFFFF' if index == 5 else ink if col == 2 else '172A26')
                if index == 5 or not index % 2:
                    cell.fill = PatternFill('solid', fgColor=ink if index == 5 else 'EFF6F1')
            page.row_dimensions[index].height = min(409, lines * 15 + 3)
        if len(rows) > 1 and title != 'Hồ sơ':
            page.auto_filter.ref = f'B5:{get_column_letter(len(headers)+1)}{len(rows)+5}'
    output = BytesIO()
    book.save(output)
    return output.getvalue()


_STYLE = """
@page { size: A4; margin: 15mm 12mm; }
body { font: 10pt/1.43 Arial, sans-serif; color: #1b302b; max-width: 820px; margin: 18px auto; }
header { color: #22513e; border-bottom: 2pt solid #22513e; padding-bottom: 10px; }
h1 { font-size: 19pt; margin: 4px 0; }
h2 { font-size: 13pt; margin: 18px 0 5px; break-after: avoid; }
table { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 9pt; }
th { text-align: left; color: #214735; background: #e0eee5; print-color-adjust: exact; }
th, td { padding: 5px; vertical-align: top; overflow-wrap: anywhere; white-space: pre-wrap; }
td { border-bottom: 1px solid #d1e1d8; }
tr { break-inside: avoid; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
@media screen { body { padding: 0 14px; } }
"""


def _printable(key, sections, partner=False):
    def cell(value):
        if isinstance(value, int):
            return f'<td class="num">{vnd(value)}</td>'
        return f'<td>{escape(str(value if value is not None else "—"))}</td>'

    summary = dict(sections[0][3])
    html = [f'<!doctype html><html lang="vi"><meta charset="utf-8"><title>Finora {escape(key)}</title>',
            f'<style>{_STYLE}</style><header>FINORA &nbsp; / &nbsp; {escape(summary["Trạng thái bản xuất"])}'
            f'<h1>{escape(summary["Vấn đề"])} &nbsp; {escape(key)}</h1>'
            + ('Bản trích cho đối tác. ' if partner else 'Đối chiếu nội bộ. ')
            + 'Finora không gửi hồ sơ hoặc chuyển tiền thật. Số tiền tính bằng đồng.</header>']
    for title, headers, widths, rows in sections:
        html.append(f'<h2>{escape(title)}</h2>')
        if not rows:
            html.append('<p>Chưa ghi nhận</p>')
            continue
        html.append('<table><colgroup>')
        html.extend(f'<col style="width:{w/sum(widths):.1%}">' for w in widths)
        html.append('</colgroup><thead><tr>' + ''.join(f'<th>{escape(h)}</th>' for h in headers) + '</tr></thead><tbody>')
        html.extend('<tr>' + ''.join(map(cell, row)) + '</tr>' for row in rows)
        html.append('</tbody></table>')
    return ''.join(html) + '</html>'


def render_export(key, sections, kind):
    if kind == 'print':
        return {'html': _printable(key, sections)}
    content = _workbook(key, sections)
    if kind in ('zip', 'partner'):
        partner = kind == 'partner'
        output = BytesIO()
        with ZipFile(output, 'w', compression=ZIP_DEFLATED) as archive:
            archive.writestr('dossier.xlsx', content)
            archive.writestr('dossier.html', _printable(key, sections, partner))
            summary = dict(sections[0][3])
            message = ('\n'.join(f'{k} · {vnd(v) if isinstance(v, int) else v}' for k, v in summary.items())
                       if partner else '\n'.join(str(summary[k]) for k in (
                           'Trạng thái bản xuất', 'Phạm vi', 'Cửa hàng', 'Hồ sơ', 'Đề xuất', 'Nơi nhận dự kiến', 'Nội dung biểu mẫu')))
            archive.writestr('message.txt', message)
            groups = [('evidence', 'Chứng từ')]
            if not partner:
                groups.extend([('orders', 'Đơn liên quan'), ('history', 'Lịch sử')])
            for filename, group in groups:
                _, headers, _, rows = next(s for s in sections if s[0] == group)
                records = [dict(zip(headers, row)) for row in rows]
                archive.writestr(filename + '.json', json.dumps(records, ensure_ascii=False, indent=2))
        content = output.getvalue()
        if partner:
            key, kind = 'Partner-' + key, 'zip'
    safe_key = re.sub('[^a-zA-Z0-9_-]', '-', key)
    return dict(filename=f'Finora-{safe_key}.{kind}', content=base64.b64encode(content).decode('ascii'))
