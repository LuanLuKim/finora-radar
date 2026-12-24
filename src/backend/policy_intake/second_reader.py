"""Independent, local Vietnamese CTC recognition of regions on the original PDF.

The subprocess receives only geometry and PDF bytes. No primary answer, vocabulary
from the merchant, credentials, hosted model, or network download is involved.
"""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
from importlib.machinery import PathFinder
import json
from math import ceil, isfinite
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from time import monotonic
import unicodedata

from backend.policy_catalog import pdf_reader

MODEL = 'PP-OCRv5-mobile-rec-vi-synth-RK3588'
REVISION = '6bf8e49a3e20eefc3b1f719b49038d22cba57706'
FILES = {
    'ppocrv5_vi_rec.onnx': (8_068_048, '7b024adc9b764447ed81704bf845c84ceb493bdf69b2f0053af2d29c184b84a3'),
    'vi_dict.txt': (2_976, '0081e7f08724242c40ca7be750260c158c2431a120db5f7e1bdff8a5afaba76d'),
}
_SLOTS = BoundedSemaphore(2)
_MAX_BYTES = 2_000_000
_TIMEOUT = 15
_MAX_WIDTH = 2048


def model_dir():
    return Path(os.getenv('FINORA_SECOND_OCR_DIR') or Path.home() / '.cache' / 'finora' / MODEL).resolve()


def _verified(name):
    size, digest = FILES[name]
    with (model_dir() / name).open('rb') as src:
        data = src.read(size + 1)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise ValueError('model integrity check failed')
    return data


def available() -> bool:
    try:
        for name in FILES:
            _verified(name)
        paths = list(sys.path)
        if deps := os.getenv('FINORA_OCR_DEPS'):
            paths.insert(0, str(Path(deps).resolve()))
        return all(PathFinder.find_spec(name, paths) for name in ('PIL', 'numpy', 'pypdfium2', 'onnxruntime'))
    except (OSError, ValueError, ImportError):
        return False


def _box(region):
    box = region.get('box') if isinstance(region, dict) else None
    if (isinstance(box, (list, tuple)) and len(box) == 4
            and all(type(n) in (int, float) and 0 <= n <= 1 for n in box)
            and box[0] < box[2] and box[1] < box[3]):
        return box
    return None


def read(raw_pdf: bytes, number: int, regions: list[dict]) -> list[str | None]:
    """Preserve order and gaps. Missing observations always require manual review."""
    missing = [None] * len(regions)
    if (not 0 < len(regions) <= pdf_reader.MAX_LAYOUT or type(number) is not int
            or not 1 <= number <= pdf_reader.MAX_PAGES or not isinstance(raw_pdf, bytes)
            or len(raw_pdf) > _MAX_BYTES or not raw_pdf.startswith(b'%PDF-')):
        return missing
    boxes = [_box(r) for r in regions]
    if not any(boxes) or not available() or not _SLOTS.acquire(blocking=False):
        return missing
    try:
        env = {k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR', 'PATH', 'LANG', 'LC_ALL', 'USERPROFILE',
                                        'HOME', 'LOCALAPPDATA') if k in os.environ}
        paths = [str(Path(__file__).resolve().parents[2])]
        if deps := os.getenv('FINORA_OCR_DEPS'):
            paths.append(str(Path(deps).resolve()))
        env.update(PYTHONPATH=os.pathsep.join(paths), FINORA_SECOND_OCR_DIR=str(model_dir()),
                   OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1')
        packet = json.dumps([number, boxes], separators=(',', ':')).encode('ascii') + b'\n' + raw_pdf
        with TemporaryDirectory(prefix='finora-second-') as temp:
            env.update(TMP=temp, TEMP=temp, TMPDIR=temp)
            response = subprocess.run(
                [sys.executable, '-B', '-P', str(Path(__file__).resolve())], cwd=temp, env=env,
                input=packet, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=_TIMEOUT,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=True)
        values = json.loads(response.stdout)
        if not isinstance(values, list) or len(values) != len(boxes):
            return missing
        return [v if box and isinstance(v, str) and 0 < len(v) <= 2048 and v.isprintable() else None
                for box, v in zip(boxes, values)]
    except (OSError, subprocess.SubprocessError, ValueError):
        return missing
    finally:
        _SLOTS.release()


def _recognize(image, box, session, chars):
    import numpy as np
    from PIL import Image

    x, y, u, v = (a * b for a, b in zip(box, image.size * 2))
    if u - x < 3 or v - y < 5:
        return None
    pad = min(32, (v - y) * .15)
    bounds = (max(0, x - pad), max(0, y - pad), min(image.width, u + pad), min(image.height, v + pad))
    with image.crop(bounds) as line:
        width = round(48 * line.width / line.height)
        if not 1 <= width <= _MAX_WIDTH:
            return None
        # A grayscale page replicated into BGR. Pad the right edge after normalization.
        data = np.zeros((1, 3, 48, max(320, width)), dtype=np.float32)
        with line.resize((width, 48), Image.Resampling.BILINEAR) as sample:
            data[:, :, :, :width] = np.asarray(sample, dtype=np.float32) / 127.5 - 1
    output = session.run(None, {'x': data})[0][0]
    if output.shape[-1] != len(chars) or not np.isfinite(output).all():
        return None
    # CTC blanks separate repeated characters, particularly important for amounts and IDs.
    ids = output.argmax(axis=1)
    keep = ids != 0
    keep[1:] &= ids[1:] != ids[:-1]
    if not keep.any() or output[keep].max(axis=1).mean() < .60:
        return None
    return unicodedata.normalize('NFC', ''.join(chars[i] for i in ids[keep])).strip() or None


def _run(raw, number, boxes):
    import onnxruntime as ort
    import pypdfium2

    ort.disable_telemetry_events()
    opts = ort.SessionOptions()
    opts.log_severity_level = 4
    opts.intra_op_num_threads = opts.inter_op_num_threads = 1
    session = ort.InferenceSession(_verified('ppocrv5_vi_rec.onnx'), sess_options=opts,
                                   providers=['CPUExecutionProvider'])
    chars = [''] + _verified('vi_dict.txt').decode('utf-8').splitlines() + [' ']
    result = [None] * len(boxes)
    with pypdfium2.PdfDocument(raw) as doc:
        if not number <= len(doc) <= pdf_reader.MAX_PAGES:
            return result
        with closing(doc[number - 1]) as page:
            w, h = page.get_size()
            scale = pdf_reader.DPI / 72
            if (not all(isfinite(n) and 0 < n <= 1440 for n in (w, h))
                    or ceil(w * scale) * ceil(h * scale) > pdf_reader.MAX_PIXELS):
                return result
            deadline = monotonic() + 10
            with closing(page.render(scale=scale, grayscale=True)) as bitmap, bitmap.to_pil() as image:
                for i, box in enumerate(boxes):
                    if monotonic() >= deadline:
                        break
                    if box:
                        result[i] = _recognize(image, box, session, chars)
    return result


if __name__ == '__main__':
    _limits = pdf_reader._limit_worker()
    _number, _boxes = json.loads(sys.stdin.buffer.readline(100_000))
    _raw = sys.stdin.buffer.read(_MAX_BYTES + 1)
    sys.stdout.buffer.write(json.dumps(_run(_raw, _number, _boxes), ensure_ascii=False).encode('utf-8'))
