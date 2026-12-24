"""Local PDF worker. Pass bytes over pipes, never via argv or a shared upload path."""
from __future__ import annotations

from contextlib import ExitStack, closing
from io import BytesIO
from base64 import b64encode
import json
from math import ceil, isfinite
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

MAX_PAGES = 50
MAX_CHARS = 200_000
MAX_LAYOUT = 600
MAX_SCANS = 10
MAX_PIXELS = 12_000_000
MAX_TOTAL_PIXELS = 90_000_000
MAX_SECONDS = 30
DPI = 300
MIN_CONFIDENCE = 0.80
_SLOTS = BoundedSemaphore(2)


def read_pdf(raw: bytes) -> tuple[list[dict], list[str]]:
    pages, warnings = _worker(raw)
    return pages, warnings


def preview(raw, number):
    if type(number) is not int or not 1 <= number <= MAX_PAGES:
        raise ValueError('invalid page')
    return _worker(raw, number)


def _worker(raw, page=0):
    """Isolate parsing and rendering. A hard deadline covers the entire document."""
    if not raw.startswith(b'%PDF-') or not _SLOTS.acquire(blocking=False):
        raise ValueError('invalid PDF or reader busy')
    try:
        env = {k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR', 'PATH', 'LANG', 'LC_ALL', 'USERPROFILE',
                                        'HOME', 'LOCALAPPDATA') if k in os.environ}
        model = os.getenv('FINORA_OCR_TESSDATA') or Path.home() / '.cache' / 'finora' / 'tessdata'
        env['FINORA_OCR_TESSDATA'] = str(Path(model).resolve())
        if deps := os.getenv('FINORA_OCR_DEPS'):
            env['PYTHONPATH'] = str(Path(deps).resolve())
        with TemporaryDirectory(prefix='finora-pdf-') as temp:
            env.update(TMP=temp, TEMP=temp, TMPDIR=temp, OMP_THREAD_LIMIT='1', OMP_NUM_THREADS='1')
            result = subprocess.run(
                [sys.executable, '-B', '-P', str(Path(__file__).resolve()), str(page)], cwd=temp, env=env,
                input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=MAX_SECONDS,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=True)
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        raise ValueError('PDF reading timed out') from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError('unreadable PDF') from None
    finally:
        _SLOTS.release()


def _limit_worker():
    memory = 768 * 1024 * 1024
    if os.name == 'posix':
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (MAX_SECONDS, MAX_SECONDS))
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    elif os.name == 'nt':
        try:
            import win32api
            import win32job
        except ImportError:
            return  # Base Windows installation still supports native text with the wall-clock cap.
        job = win32job.CreateJobObject(None, '')
        info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        info['ProcessMemoryLimit'] = memory
        info['BasicLimitInformation']['LimitFlags'] = win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
        win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())
        return job


def _native_page(page):
    """A searchable footer can hide a scan. A high-resolution logo alone is not a scan."""
    resources = page.get('/Resources')
    objects = resources.get_object().get('/XObject') if resources else None
    image_area = 0.0

    def measure(op, operands, matrix, text_matrix):
        nonlocal image_area
        if op == b'Do' and objects and operands:
            item = objects.get_object().get(operands[0])
            if not item or item.get_object().get('/Subtype') != '/Image':
                return
        elif op != b'INLINE IMAGE':
            return
        # Images paint the transformed unit square, regardless of source DPI.
        a, b, c, d = matrix[:4]
        image_area += abs(a * d - b * c)

    native = page.extract_text(visitor_operand_before=measure) or ''
    area = float(page.cropbox.width) * float(page.cropbox.height)
    needs_ocr = image_area >= 0.2 * area or '\ufffd' in native or (
        not native.strip() and bool(page.get('/Contents')))
    return native, needs_ocr


def _preview(raw, number):
    import pypdfium2
    with pypdfium2.PdfDocument(raw) as doc, closing(doc[number-1]) as page:
        width, height = page.get_size()
        if not all(isfinite(n) and 0 < n <= 1440 for n in (width, height)):
            raise ValueError('unsupported dimensions')
        with closing(page.render(scale=min(3, 2200 / max(width, height)))) as bitmap:
            with bitmap.to_pil() as image, BytesIO() as out:
                image.convert('RGB').save(out, 'JPEG', quality=90)
                return b64encode(out.getvalue()).decode('ascii')


def _rect(box, width, height, inverse=None, turns=0):
    """Map a run back to the unmodified preview, including page rotation or deskew."""
    x, y, u, v = box
    points = [(x, y), (u, y), (u, v), (x, v)]
    if inverse is not None:
        points = [inverse @ (a, b, 1) for a, b in points]
    points = [(a / width, b / height) for a, b in points]
    for _ in range(turns):
        points = [(1 - b, a) for a, b in points]
    xs, ys = zip(*points)
    return [round(float(max(0, min(1, n))), 5) for n in (min(xs), min(ys), max(xs), max(ys))]


def _layout(text, tokens, width, height, inverse=None, turns=0):
    """Match glyphs or OCR words in order. Never rewrite text or search ahead for a similar value."""
    rows = []
    start = end = pos = 0
    box = None

    def flush():
        if box and len(rows) < MAX_LAYOUT:
            coords = _rect(box, width, height, inverse, turns)
            if coords[0] < coords[2] and coords[1] < coords[3]:
                rows.append([start, end, coords])

    for token, bounds, new_line in tokens:
        token = token.strip()
        if not token:
            continue
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if not text.startswith(token, pos) or len(token.splitlines()) != 1:
            return []
        x, y, u, v = bounds
        if not all(map(isfinite, bounds)):
            return []
        if box:
            a, b, c, d = box
            # A table often has a single text line and no delimiter between adjacent cells.
            gap = x - c
            separate = gap > 1.2 * max(d - b, v - y) or u < a or y > d or v < b
            if new_line or separate or any(ch not in ' \t\xa0' for ch in text[end:pos]):
                flush()
                box = None
        if not box:
            start = pos
            box = bounds
        else:
            box = (min(a, x), min(b, y), max(c, u), max(d, v))
        pos += len(token)
        end = pos
    if text[pos:].strip():
        return []
    flush()
    return rows


def _native_layout(raw, pages):
    """Use PDFium's actual glyph positions only if they agree with the pypdf transcription."""
    try:
        import pypdfium2 as pdfium
    except (ImportError, OSError):
        return

    def glyphs(layer, left, top):
        count = layer.count_chars()
        if count > MAX_CHARS:
            return
        for i in range(count):
            char = chr(pdfium.raw.FPDFText_GetUnicode(layer, i))
            if not char.isspace():
                x, y, u, v = layer.get_charbox(i)
                yield char, (x - left, top - v, u - left, top - y), False

    try:
        with pdfium.PdfDocument(raw) as doc:
            if len(doc) != len(pages):
                return
            for row in pages:
                if row['method'] != 'native' or not row['text'].strip():
                    continue
                with closing(doc[row['page'] - 1]) as page:
                    left, bottom, right, top = page.get_bbox()
                    if not all(isfinite(n) and 0 < n <= 1440 for n in page.get_size()):
                        continue
                    # Read in content order even for an upside-down page. This copy is never saved.
                    turns = page.get_rotation() // 90
                    if turns:
                        page.set_rotation(0)
                    with closing(page.get_textpage()) as layer:
                        layout = _layout(row['text'], glyphs(layer, left, top), right - left, top - bottom,
                                         turns=turns)
                    if layout:
                        row['layout'] = layout
    except (pdfium.PdfiumError, ValueError, OSError, ArithmeticError):
        # Geometry is optional. Never discard a valid transcription if the second reader fails.
        return


def _variants(image):
    """Correct shadows and skew. Keep the inverse mapping to the unmodified PDF."""
    try:
        import cv2 as cv
        import numpy as np
        from PIL import Image
    except ImportError:
        yield image, None
        return
    cv.setNumThreads(1)
    src = np.asarray(image)
    h, w = src.shape
    thumb = cv.resize(src, (max(15,w//64), max(15,h//64)), interpolation=cv.INTER_AREA)
    white = cv.morphologyEx(thumb, cv.MORPH_CLOSE, np.ones((7,3),np.uint8))
    shadow = np.percentile(white, 10) < 205
    if shadow:
        src = cv.divide(src, cv.resize(np.maximum(white, 32), (w, h)), scale=255)
    mask = (src[::2, ::2] < 148).astype(np.uint8)
    vertical = mask.mean(0).var() > mask.mean(1).var()*1.5
    if vertical:
        mask = cv.rotate(mask, cv.ROTATE_90_COUNTERCLOCKWISE)
    span = mask.shape[1]
    lines = cv.morphologyEx(mask, cv.MORPH_CLOSE, np.ones((3,max(12,span//36)),np.uint8))
    angles = []
    for contour in cv.findContours(lines, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]:
        _, (a,b), angle = cv.minAreaRect(contour)
        if a < b:
            angle -= 90
        if min(a,b) > 2 and max(a,b) > span*.2 and abs(angle) < 12:
            angles.append(angle)
    skew = float(np.median(angles)) if len(angles) >= 3 else 0
    if abs(skew) < .35:
        skew = 0
    if not vertical and not skew:
        yield (Image.fromarray(src) if shadow else image), None
        return
    tw, th = (h,w) if vertical else (w,h)
    for angle in ([90, -90] if vertical else [0]):
        mat = cv.getRotationMatrix2D((w/2,h/2), angle + skew, 1)
        mat[:,2] += [(tw-w)/2,(th-h)/2]
        yield Image.fromarray(cv.warpAffine(src, mat, (tw,th), borderValue=255)), cv.invertAffineTransform(mat)


def _recognize(image, engine):
    from tesserocr import RIL

    def words():
        it = engine.GetIterator()
        while it:
            box = it.BoundingBox(RIL.WORD)
            if box:
                yield it.GetUTF8Text(RIL.WORD) or '', box, it.IsAtBeginningOf(RIL.TEXTLINE)
            if not it.Next(RIL.WORD):
                break

    best = None
    w,h = image.size
    for frame, inverse in _variants(image):
        engine.SetImage(frame)
        engine.SetSourceResolution(DPI)
        text = engine.GetUTF8Text() or ''
        score = max(0, min(engine.MeanTextConf(), 100)) / 100
        lines = []
        it = engine.GetIterator()
        while it and text.strip() and len(lines) < 600:
            box = it.BoundingBox(RIL.TEXTLINE)
            line = it.GetUTF8Text(RIL.TEXTLINE)
            if box and line:
                lines.append((' '.join(line.split()), _rect(box, w, h, inverse)))
            if not it.Next(RIL.TEXTLINE):
                break
        del it
        if best is None or score > best[1]:
            try:
                layout = _layout(text, words(), w, h, inverse) if text.strip() else []
            except (RuntimeError, ValueError):
                layout = []
            best = text, score, lines, layout
        engine.Clear()
    return best


def _render(page, engine, budget):
    width, height = page.get_size()
    if not all(isfinite(n) and 0 < n <= 1440 for n in (width, height)):
        raise ValueError('unsupported page dimensions')
    pixels = ceil(width * DPI / 72) * ceil(height * DPI / 72)
    if pixels > min(MAX_PIXELS, budget):
        raise ValueError('rendering budget exceeded')
    with closing(page.render(scale=DPI / 72, grayscale=True)) as bitmap:
        with bitmap.to_pil() as image:
            text, score, lines, layout = _recognize(image, engine)
    return text, score, pixels, lines, layout


def _scan_reader(stack, raw):
    model = Path(os.environ['FINORA_OCR_TESSDATA'])
    if not (model / 'vie.traineddata').is_file():
        return None
    try:
        import pypdfium2
        import tesserocr
        import PIL.Image  # noqa: F401 - verify the optional bitmap adapter before rendering.
        engine = stack.enter_context(tesserocr.PyTessBaseAPI(path=str(model), lang='vie',
                                                            psm=tesserocr.PSM.AUTO))
    except (ImportError, OSError, RuntimeError):
        return None
    return stack.enter_context(pypdfium2.PdfDocument(raw)), engine


def _extract_pages(raw):
    from pypdf import PdfReader
    reader = PdfReader(BytesIO(raw))
    if reader.is_encrypted or not 0 < len(reader.pages) <= MAX_PAGES:
        raise ValueError('unsupported PDF')
    pages, warnings, scans = [], [], []
    total = 0
    for number, page in enumerate(reader.pages, 1):
        native, needs_ocr = _native_page(page)
        total += len(native)
        if total > MAX_CHARS:
            raise ValueError('document too large')
        pages.append(dict(page=number, text=native, method='native', confidence=None))
        if needs_ocr:
            scans.append(pages[-1])
    if not scans:
        return pages, warnings
    with ExitStack() as stack:
        scanner = _scan_reader(stack, raw)
        if scanner is None:
            for row in scans:
                if not row['text'].strip():
                    row['method'] = 'ocr'
                else:
                    row['incomplete'] = True
                warnings.append(f"Trang {row['page']} cần OCR. Chưa cài hoặc chưa cấu hình OCR tiếng Việt. "
                                'Hãy kiểm tra ảnh gốc hoặc dán văn bản.')
            return pages, warnings
        renderer, engine = scanner
        if len(scans) > MAX_SCANS or len(renderer) != len(pages):
            raise ValueError('unsupported scan count')
        remaining = MAX_TOTAL_PIXELS
        for row in scans:
            number = row['page']
            with closing(renderer[number - 1]) as image_page:
                text, score, pixels, lines, layout = _render(image_page, engine, remaining)
            remaining -= pixels
            total += len(text) - len(row['text'])
            if total > MAX_CHARS:
                raise ValueError('document too large')
            row.update(text=text, method='ocr', confidence=score, lines=lines)
            if layout:
                row['layout'] = layout
            if not text.strip() or score < MIN_CONFIDENCE:
                warnings.append(f'Trang {number} có chất lượng OCR thấp. Cần đối chiếu bản gốc.')
            else:
                warnings.append(f'Trang {number} dùng OCR. Đối chiếu số tiền, ngày và điều kiện với ảnh gốc.')
    return pages, warnings


def _read(raw):
    pages, warnings = _extract_pages(raw)
    if any(row['method'] == 'native' and row['text'].strip() for row in pages):
        _native_layout(raw, pages)
    return pages, warnings


if __name__ == '__main__':
    limits = _limit_worker()
    number = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    raw = sys.stdin.buffer.read()
    result = _preview(raw, number) if number else _read(raw)
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode('utf-8'))
