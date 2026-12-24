"""Read one approved synthetic notice: a typed fixture, Tesseract on this machine, or VNPT SmartReader.

``local`` reads the scan with the open source Tesseract engine (Apache-2.0). Nothing leaves the machine.

The live request format is not written here: the organiser has not given us the API document, so there is no guessed
endpoint or payload. A deployment supplies ``transport`` once that document is available. A failed live read is reported
as failed. It never turns into a fixture on its own.
"""
from __future__ import annotations

import os
from base64 import b64encode
from collections.abc import Callable
from io import BytesIO
from pathlib import Path

from backend.common.paths import REPO

SAMPLES = {'notice-qr-prefix': ('notice.txt', 'notice.png')}
FOLDER = REPO / 'datasets/vnpt'
MAX_BYTES = 5_000_000
MAX_PIXELS = 20_000_000
WEAK_READ = 0.7
PNG, JPEG = b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff'


class ReaderError(Exception):
    """Carries a stable code only, never a key, an address or a provider message."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def mode() -> str:
    value = os.environ.get('FINORA_VNPT_OCR', 'fixture').strip().casefold()
    if value not in ('fixture', 'local', 'live'):
        raise ValueError('FINORA_VNPT_OCR must be fixture, local or live')
    return value


def _clean(answer) -> list[dict]:
    pages = answer.get('pages') if isinstance(answer, dict) else None
    if not isinstance(pages, list) or not pages or len(pages) > 20:
        raise ReaderError('MALFORMED_ANSWER')
    out = []
    for number, page in enumerate(pages, 1):
        text, score = (page.get('text'), page.get('confidence')) if isinstance(page, dict) else (None, None)
        if not isinstance(text, str) or len(text) > 20_000:
            raise ReaderError('MALFORMED_ANSWER')
        out.append(dict(page=number, text=text, confidence=score if type(score) in (int, float) and 0 <= score <= 1 else None))
    return out


def scan_image(sample_id: str, folder: Path = FOLDER) -> str:
    """The original scan as base64, so a person can compare it with the text that was read."""
    return b64encode((folder / SAMPLES[sample_id][1]).read_bytes()).decode()


def tesseract(*, data: bytes, timeout: float) -> dict:
    """Vietnamese text of one PNG. Uses the pinned model that scripts/setup_policy_ocr.py installs."""
    model = Path(os.environ.get('FINORA_OCR_TESSDATA') or Path.home() / '.cache/finora/tessdata')
    if not (model / 'vie.traineddata').is_file():
        raise ReaderError('OCR_NOT_INSTALLED')
    try:
        import tesserocr
        from PIL import Image
    except ImportError:
        raise ReaderError('OCR_NOT_INSTALLED') from None
    with Image.open(BytesIO(data)) as image, tesserocr.PyTessBaseAPI(path=str(model), lang='vie', psm=tesserocr.PSM.AUTO) as engine:
        if image.width * image.height > MAX_PIXELS:
            raise ReaderError('UNSUPPORTED_FILE')
        engine.SetImage(image.convert('L'))
        if not engine.Recognize(int(timeout * 1000)):
            raise TimeoutError
        text, confidence = engine.GetUTF8Text().strip(), engine.MeanTextConf() / 100
    # Cleaning a bad scan was tried and produced wrong values, so a weak read is refused instead.
    if not text or confidence < WEAK_READ:
        raise ReaderError('SCAN_TOO_POOR')
    return dict(pages=[dict(text=text, confidence=confidence)])


def read_notice(sample_id: str, reader_mode: str | None = None, *, folder: Path = FOLDER,
                transport: Callable[..., dict] | None = None, timeout: float = 20.0) -> dict:
    if sample_id not in SAMPLES:
        raise KeyError('unknown sample')
    reader_mode = reader_mode or mode()
    typed, scan = (folder / name for name in SAMPLES[sample_id])
    if reader_mode == 'fixture':
        return dict(sample_id=sample_id, mode='fixture', provider='typed copy', source_ref=f'datasets/vnpt/{typed.name}',
                    pages=[dict(page=1, text=typed.read_text(encoding='utf-8'), confidence=None)])
    answer = read_image(scan.read_bytes(), reader_mode, transport=transport, timeout=timeout)
    return dict(answer, sample_id=sample_id, source_ref=f'datasets/vnpt/{scan.name}')


def read_image(data: bytes, reader_mode: str, *, transport: Callable[..., dict] | None = None, timeout: float = 20.0) -> dict:
    """One PNG or JPEG through the local engine or VNPT SmartReader. There is no typed copy to fall back on."""
    if not data or len(data) > MAX_BYTES or not data.startswith((PNG, JPEG)):
        raise ReaderError('UNSUPPORTED_FILE')
    if reader_mode == 'local':
        provider, transport, sent = 'Tesseract', transport or tesseract, {}
    elif reader_mode == 'live':
        url, key = os.environ.get('FINORA_VNPT_OCR_URL', ''), os.environ.get('FINORA_VNPT_OCR_KEY', '')
        if not url or not key:
            raise ReaderError('NOT_CONFIGURED')
        if transport is None:
            raise ReaderError('API_CONTRACT_NOT_AVAILABLE')
        provider, sent = 'VNPT SmartReader', dict(url=url, key=key, media_type='image/png' if data.startswith(PNG) else 'image/jpeg')
    else:
        raise ValueError('unknown reader mode')
    try:
        answer = transport(data=data, timeout=timeout, **sent)
    except TimeoutError:
        raise ReaderError('TIMEOUT') from None
    except ReaderError:
        raise
    except Exception:                      # noqa: BLE001 - provider details may hold a key or an address
        raise ReaderError('PROVIDER_FAILED') from None
    return dict(mode=reader_mode, provider=provider, pages=_clean(answer))
