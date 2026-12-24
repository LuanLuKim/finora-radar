"""Install the optional local reader and verify the pinned Vietnamese model.

Online:  python -B scripts/setup_policy_ocr.py --install --download
Offline: python -B scripts/setup_policy_ocr.py --source path/to/vie.traineddata
"""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile
import tomllib
from urllib.request import urlopen


MODEL_URL = 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/vie.traineddata'
MODEL_SHA256 = '79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1'
MAX_BYTES = 16 * 1024 * 1024


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true', help='Install optional Python packages via pip')
    model = parser.add_mutually_exclusive_group()
    model.add_argument('--download', action='store_true', help='Fetch the pinned Vietnamese model')
    model.add_argument('--source', type=Path, help='Use a local copy of the pinned model')
    args = parser.parse_args()
    directory = Path(os.getenv('FINORA_OCR_TESSDATA') or Path.home() / '.cache' / 'finora' / 'tessdata')
    target = directory / 'vie.traineddata'
    if args.install:
        project = Path(__file__).resolve().parents[1] / 'pyproject.toml'
        packages = tomllib.loads(project.read_text('utf-8'))['project']['optional-dependencies']['ocr']
        subprocess.run([sys.executable, '-m', 'pip', 'install', *packages], check=True)
    if not (args.download or args.source or target.is_file()):
        parser.error('Choose --download or --source to install vie.traineddata.')
    with urlopen(MODEL_URL, timeout=25) if args.download else (args.source or target).open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or sha256(data).hexdigest() != MODEL_SHA256:
        parser.error('Unrecognized model. No model file was written.')
    if args.download or args.source:
        directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=directory, delete=False) as output:
            staged = Path(output.name)
            output.write(data)
        try:
            staged.replace(target)
        finally:
            staged.unlink(missing_ok=True)
    print(f'Verified Vietnamese OCR model at {target}')


if __name__ == '__main__':
    main()
