"""Local private PDFs. Only a current ledger record can address a stored original."""
from __future__ import annotations

from base64 import b64encode
from hashlib import sha256
import os
import json
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from backend.common.paths import REPO
from backend.policy_catalog import documents


_MAX_BYTES = 2_000_000  # Same decoded limit as library.prepare.
_MAX_TEXT_BYTES = 5_000_000  # Includes up to 50 × 600 regions as well as the PDF text.
_WEB = REPO / 'src' / 'frontend' / 'public'


class IntegrityError(Exception):
    """Never return bytes which do not match the indexed original."""


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _path(mid, row, *, create=False):
    if (not mid or row.get('merchant_id') != mid or 'contract_id' not in row
            or row.get('source_kind') != 'private_contract' or row.get('format') != 'pdf'
            or row.get('url') or row.get('superseded')
            or not re.fullmatch('[a-f0-9]{64}', row.get('sha256') or '')):
        raise FileNotFoundError()
    root = Path(os.path.abspath(os.environ.get('FINORA_CONTRACTS_DIR') or REPO / 'var' / 'policy-contracts'))
    if root.is_relative_to(_WEB):
        raise IntegrityError()
    # Neither a merchant ID nor a contract number or title is ever a path segment.
    # A second local database gets its own namespace even under the same storage root.
    db = os.environ.get('FINORA_DB_PATH') or REPO / 'var' / 'finora.sqlite'
    scope = json.dumps([os.path.normcase(os.path.abspath(db)), mid, row['contract_id']])
    directory = root / sha256(scope.encode()).hexdigest()
    for part in [*reversed(directory.parents), directory]:
        if create:
            part.mkdir(mode=0o700, exist_ok=True)
        info = part.lstat()
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            raise IntegrityError()
    return directory / (row['sha256'] + '.pdf')


def _regular(info):
    if _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise IntegrityError()


def _check(raw, row):
    if (len(raw) > _MAX_BYTES or not raw.startswith(b'%PDF-')
            or sha256(raw).hexdigest() != row['sha256']):
        raise IntegrityError()


def save(mid, row, body):
    """Store only the exact PDF already parsed and accepted by library.prepare."""
    _, _, raw = documents._decode(dict(format=row['format'], source_kind=row['source_kind'],
                                        content=body.get('content')))
    _check(raw, row)
    path = _path(mid, row, create=True)
    _atomic(path, raw)


def _atomic(path, raw):
    try:
        _regular(path.lstat())
    except FileNotFoundError:
        pass
    temp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _read(mid, row):
    path = _path(mid, row)
    raw = _read_bytes(path, _MAX_BYTES)
    _check(raw, row)
    return raw


def _read_bytes(path, limit):
    before = path.lstat()
    _regular(before)
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        opened = os.fstat(stream.fileno())
        _regular(opened)
        if not os.path.samestat(before, opened):
            raise IntegrityError()
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise IntegrityError()
    return raw


def save_text(mid, row, pages):
    """Keep full text beside the private PDF, outside public previews and prompt inputs."""
    raw = json.dumps(pages, ensure_ascii=False, separators=(',',':')).encode()
    if len(raw) > _MAX_TEXT_BYTES:
        raise ValueError('layout too large')
    digest = sha256(raw).hexdigest()
    _atomic(_path(mid, row, create=True).with_name(digest+'.json'), raw)
    return digest


def read_text(mid, row, digest):
    if not re.fullmatch(r'[a-f0-9]{64}', digest):
        raise IntegrityError()
    path = _path(mid,row).with_name(digest+'.json')
    if not path.exists():
        path = _path(mid,row).with_suffix('.'+digest+'.json')
    raw = _read_bytes(path, _MAX_TEXT_BYTES)
    if sha256(raw).hexdigest() != digest:
        raise IntegrityError()
    return json.loads(raw)


def available(mid, row):
    try:
        _read(mid, row)
        return True
    except (OSError, IntegrityError):
        return False


def download(mid, row):
    raw = _read(mid, row)
    return dict(filename=f"hop-dong-{row['sha256'][:12]}.pdf", sha256=row['sha256'],
                content=b64encode(raw).decode('ascii'))
