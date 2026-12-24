"""Read value-only merchant spreadsheets in memory, with bounded expansion."""
from __future__ import annotations

import io
from datetime import date, datetime
from decimal import Decimal
import re
from zipfile import ZipFile

MAX_FILE_BYTES = 2 * 1024 * 1024


def read_sheets(raw: bytes, *, preserve_percent: bool = False) -> dict[str, list[list[str]]]:
    from openpyxl import load_workbook
    if not 0 < len(raw) <= MAX_FILE_BYTES:
        raise ValueError("Tệp Excel trống hoặc lớn hơn 2 MB.")
    try:
        with ZipFile(io.BytesIO(raw)) as book:
            parts = book.infolist()
            if (len(parts) > 250 or sum(p.file_size for p in parts) > 16 * 1024**2
                    or any(p.flag_bits & 1 or p.filename.lower().endswith('vbaproject.bin') for p in parts)):
                raise ValueError("Tệp Excel chứa macro, có mật khẩu hoặc quá lớn khi giải nén.")
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        result = {}
        cells = 0
        try:
            for sheet in workbook.worksheets:
                if sheet.sheet_state != "visible":
                    continue
                sheet.reset_dimensions()
                rows = []
                for source in sheet.iter_rows():
                    cells += len(source)
                    if len(rows) >= 10001 or len(source) > 128 or cells > 250000:
                        raise ValueError("Bảng quá lớn. Tách nhỏ còn tối đa 10.000 dòng, 128 cột.")
                    row = []
                    for cell in source:
                        if cell.data_type in {"f","e"}:
                            raise ValueError("Có công thức hoặc ô lỗi. Dán dưới dạng giá trị trước khi nhập.")
                        value = cell.value
                        if isinstance(value, (datetime, date)):
                            value = value.isoformat()
                        if isinstance(value, float) and value.is_integer():
                            value = int(value)
                        if (preserve_percent and type(value) in (int, float)
                                and re.fullmatch(r'0(?:\.0+)?%', cell.number_format or '')):
                            value = format(Decimal(str(value)) * 100, 'f') + '%'
                        row.append('' if value is None else str(value).strip())
                    rows.append(row)
                if any(any(row) for row in rows):
                    result[sheet.title] = rows
            if not result:
                raise ValueError("Không tìm thấy trang tính có dữ liệu.")
            return result
        finally:
            workbook.close()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Không đọc được Excel. Kiểm tra tệp .xlsx và mật khẩu.") from exc
