"""Batched yes/no checks for already masked text via Google's Decisions API."""
from __future__ import annotations

import json
import os
import re
from http.client import HTTPException, HTTPSConnection
from threading import TIMEOUT_MAX
from time import monotonic, sleep

from .llm import ENV_PATH, provider_request

_MODEL = 'gemini-decision-2'
_HOST = 'generativelanguage.googleapis.com'
_PATH = '/v1beta/decisions'
_CONFIG = ('GEMINI_DECISION_MODEL', 'GEMINI_API_KEY', 'GEMINI_API_KEY_BACKUP')
_MAX_RESPONSE = 256 * 1024
_RETRY_DELAY = 0.2
_BUSY_DELAYS = (1.0, 2.0, 3.0)  # The service limits calls per second. Wait inside the same time budget.
_REPLY_TIMEOUT = 4.0  # An ordinary reply takes well under a second. A silent connection is dropped and tried once more.
_CONNECT_TIMEOUT = 2.0  # Per address: the host has many, and an unreachable one must not use up the whole budget.


class DecisionError(Exception):
    """Only stable local codes cross the transport boundary."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _settings() -> dict[str, str]:
    values = {}
    try:
        if ENV_PATH.is_file():
            for line in ENV_PATH.read_text(encoding='utf-8-sig').splitlines():
                key, sep, value = line.strip().removeprefix('export ').partition('=')
                if sep and key.strip() in _CONFIG:
                    values[key.strip()] = value.strip().strip('"\'')
    except (OSError, UnicodeError):
        raise DecisionError('invalid_config') from None
    values.update({key: os.environ[key] for key in _CONFIG if key in os.environ})
    return values


def _model(settings: dict[str, str]) -> str:
    if settings.get('GEMINI_DECISION_MODEL', _MODEL).strip() != _MODEL:
        raise DecisionError('invalid_model')
    return _MODEL


def get_model() -> str:
    return _model(_settings())


def _unique_object(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise DecisionError('invalid_response')
    return result


def _invalid_number(_number: str):
    raise DecisionError('invalid_response')


def _parse(raw: bytes) -> dict:
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object, parse_constant=_invalid_number)
    except (ValueError, RecursionError):
        raise DecisionError('invalid_response') from None
    if not isinstance(data, dict):
        raise DecisionError('invalid_response')
    return data


def _scores(raw: bytes, ids: tuple[str, ...]) -> dict[str, float]:
    data = _parse(raw)
    answers = data.get('answers')
    if ('error' in data or data.get('model', _MODEL) != _MODEL or
            not isinstance(answers, dict) or answers.keys() != set(ids)):
        raise DecisionError('invalid_response')
    scores = {}
    for key in ids:
        answer = answers[key]
        if not isinstance(answer, dict) or answer.get('type') != 'noul':
            raise DecisionError('invalid_response')
        for value in (answer.get('noul'), answer.get('confidence', 0)):
            if type(value) not in (int, float) or not 0 <= value <= 1:
                raise DecisionError('invalid_response')
        # 'confidence' measures certainty in either direction, not P(yes).
        scores[key] = float(answer['noul'])
    return scores


def _bad_key(status: int, raw: bytes) -> bool:
    if status == 401:
        return True
    if status not in (400, 403):
        return False
    try:
        error = _parse(raw).get('error')
    except DecisionError:
        return False
    details = error.get('details') if isinstance(error, dict) else None
    return isinstance(details, list) and any(
        isinstance(item, dict) and item.get('reason') in ('API_KEY_INVALID', 'API_KEY_EXPIRED')
        for item in details)


def _exchange(body: bytes, key: str, remaining: float) -> tuple[int, bytes, bool]:
    # A direct TLS connection never follows redirects or sends the key via a URL.
    deadline = monotonic() + remaining
    conn = HTTPSConnection(_HOST, timeout=min(remaining, _CONNECT_TIMEOUT))
    try:
        conn.connect()
        conn.sock.settimeout(max(0.001, min(_REPLY_TIMEOUT, deadline - monotonic())))
        conn.request('POST', _PATH, body, {'Content-Type': 'application/json', 'x-goog-api-key': key})
        with conn.getresponse() as response:
            raw = response.read(_MAX_RESPONSE + 1)
            if len(raw) > _MAX_RESPONSE:
                raise DecisionError('invalid_response')
            return response.status, raw, 'Retry-After' in response.headers
    finally:
        conn.close()


def _request(body: bytes, keys: tuple[str, ...], ids: tuple[str, ...], deadline: float) -> dict[str, float]:
    # One retry across all credentials for this read-only check. Never retry a verdict.
    retried, busy = False, iter(_BUSY_DELAYS)
    for key in keys:
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise DecisionError('timeout')
            try:
                status, raw, backoff = _exchange(body, key, remaining)
            except (ConnectionResetError, ConnectionAbortedError):
                failure = 'transport'
            except TimeoutError:
                failure = 'timeout'
            else:
                if status == 200:
                    return _scores(raw, ids)
                if _bad_key(status, raw):
                    break
                failure = f'http_{status}'
                if status == 429 and (wait := next(busy, None)) and deadline - monotonic() > wait:
                    sleep(wait)
                    continue
                if backoff or status not in (502, 503, 504):
                    raise DecisionError(failure)
            if retried or deadline - monotonic() <= _RETRY_DELAY:
                raise DecisionError(failure)
            retried = True
            sleep(_RETRY_DELAY)
    raise DecisionError('invalid_key')


def score_checks(context: str, questions: dict[str, str], *, timeout: float = 10.0) -> dict[str, float]:
    """Return P(yes) for each requested ID, or fail the whole batch."""
    if type(timeout) not in (int, float) or not 0 < timeout <= TIMEOUT_MAX:
        raise DecisionError('timeout')
    deadline = monotonic() + timeout
    if (not isinstance(context, str) or not context.strip() or not isinstance(questions, dict)
            or not 1 <= len(questions) <= 1000
            or any(not isinstance(k, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', k)
                   or not isinstance(q, str) or not q.strip() for k, q in questions.items())):
        raise DecisionError('invalid_request')
    settings = _settings()
    model = _model(settings)
    primary = settings.get('GEMINI_API_KEY', '').strip()
    backup = settings.get('GEMINI_API_KEY_BACKUP', '').strip()
    token = r'[A-Za-z0-9._~+/-]+=*'
    if not re.fullmatch(token, primary):
        raise DecisionError('missing_key')
    keys = (primary, backup) if backup != primary and re.fullmatch(token, backup) else (primary,)
    payload = {k: {'type': 'noul', 'instructions': q} for k, q in questions.items()}
    body = json.dumps({'model': model, 'input': context, 'questions': payload}).encode()
    try:
        return provider_request(_request, body, keys, tuple(payload), deadline=deadline)
    except TimeoutError:
        raise DecisionError('timeout') from None
    except (OSError, HTTPException, ValueError):
        raise DecisionError('transport') from None
