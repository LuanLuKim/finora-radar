"""Measure the open source reader on synthetic scans: does each notice field survive the image?

python -B -m scripts.vnpt.ocr_bench --out var/vnpt/ocr.json
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from io import BytesIO
from pathlib import Path

from .build import ROOT

from backend.policy_intake.notice_draft import REQUIRED, parse_notice       # noqa: E402
from backend.policy_intake.vnpt_smartreader import ReaderError, tesseract   # noqa: E402

FONTS = ('dejavu/DejaVuSerif.ttf', 'dejavu/DejaVuSans.ttf', 'liberation2/LiberationSerif-Regular.ttf', 'liberation2/LiberationSans-Regular.ttf')
# name -> rotation in degrees, blur radius, noise level, scale
QUALITY = {'clean': (0, 0, 0, 1), 'skewed': (1.5, .6, 12, 1), 'poor': (2.5, 1.2, 30, .7)}


def notice(rng: random.Random) -> tuple[str, dict]:
    partner, prefix = f'P{rng.randint(1, 99):02d}', rng.choice(['QR-', 'VN-', 'PAY_', 'TX#', 'MB-', 'Q2-'])
    month, day = rng.randint(1, 12), rng.randint(1, 28)
    rail, words, other = rng.choice([('VIETQR', 'VietQR', 'thẻ'), ('CARD', 'thẻ', 'VietQR')])
    text = (f'THÔNG BÁO THAY ĐỔI ĐỊNH DẠNG MÃ THAM CHIẾU\n\nĐối tác: {partner}\n\n'
            f'Từ ngày {day:02d}/{month:02d}/2026, mã tham chiếu trên tệp quyết toán có thêm tiền tố "{prefix}" ở đầu.\n'
            f'Thay đổi này áp dụng cho kênh {words}.\nKhông áp dụng cho giao dịch {other}.\nSố tiền và phí không thay đổi.')
    return text, dict(partner_id=partner, rail=rail, prefix=prefix, effective_from=f'2026-{month:02d}-{day:02d}')


def scan(text: str, font: str, quality: str, rng: random.Random) -> bytes:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    angle, blur, noise, scale = QUALITY[quality]
    image = Image.new('L', (1240, 620), 250)
    ImageDraw.Draw(image).multiline_text((90, 80), text, fill=25, font=ImageFont.truetype(f'/usr/share/fonts/truetype/{font}', 24), spacing=20)
    image = image.rotate(rng.uniform(-angle, angle), fillcolor=250, resample=Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(blur))
    image = image.resize((int(1240 * scale), int(620 * scale)))
    pixels = np.asarray(image, dtype=float) + np.random.default_rng(rng.randrange(2**32)).normal(0, noise, (image.height, image.width))
    out = BytesIO()
    Image.fromarray(pixels.clip(0, 255).astype('uint8')).save(out, 'PNG')
    return out.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=44)
    parser.add_argument('--each', type=int, default=20)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    rng, rows, started = random.Random(args.seed), {}, time.perf_counter()
    for quality in QUALITY:
        good, silent, refused, typed_ok = dict.fromkeys(REQUIRED, 0), 0, 0, 0
        for number in range(args.each):
            text, want = notice(rng)
            typed_ok += all(parse_notice(text, 'typed')['fields'][k] == want[k] for k in REQUIRED)
            data = scan(text, FONTS[number % len(FONTS)], quality, rng)
            try:
                got = parse_notice(tesseract(data=data, timeout=20)['pages'][0]['text'], 'scan')['fields']
            except ReaderError:
                refused += 1
                continue
            for key in REQUIRED:
                good[key] += got[key] == want[key]
            # A wrong value is worse than an empty one: an empty field is handed to a person.
            silent += sum(got[key] is not None and got[key] != want[key] for key in REQUIRED)
        rows[quality] = dict(images=args.each, refused=refused, correct=good, wrong_values=silent, parser_correct_on_typed_text=typed_ok)
    total = args.each * len(QUALITY) * len(REQUIRED)
    report = dict(engine='Tesseract, tessdata_fast vie', source='synthetic images', seed=args.seed, quality=rows,
                  fields_correct=sum(sum(r['correct'].values()) for r in rows.values()), fields_total=total,
                  seconds_per_image=round((time.perf_counter() - started) / (args.each * len(QUALITY)), 2),
                  limits=['Ảnh do máy dựng từ một mẫu câu, chưa phải bản scan thật.'])
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + '\n', encoding='utf-8')
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
