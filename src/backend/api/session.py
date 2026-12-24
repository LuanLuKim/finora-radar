"""Signed demo selection. Account membership is read afresh on every request."""
import hmac
import os
import secrets
import time
from http.cookies import CookieError, SimpleCookie

from .account import ACCOUNT_ID, DEMO_PROFILES

_SECRET = (os.getenv('FINORA_SESSION_SECRET') or secrets.token_urlsafe(32)).encode()
_COOKIE = 'finora_session'
_LIFETIME = 8 * 3600


def accounts():
    return {'accounts': [dict(account_id=key, name=DEMO_PROFILES[key]['name'],
                              role='owner' if key == ACCOUNT_ID else 'accountant',
                              role_label=label)
                         for key, label in [('ACC-MAI', 'Kế toán'), ('ACC-KHOA', 'Kế toán duyệt bước hai'),
                                            (ACCOUNT_ID, 'Chủ doanh nghiệp')]]}


def _sign(value):
    return hmac.digest(_SECRET, value.encode(), 'sha256').hex()


def cookie(account_id=None):
    value = '; Max-Age=0'
    if account_id:
        token = f'{account_id}.{int(time.time()) + _LIFETIME}.{secrets.token_hex(16)}'
        value = f'{token}.{_sign(token)}'
    secure = '; Secure' if os.getenv('FINORA_COOKIE_SECURE') == '1' else ''  # Set behind HTTPS.
    return f'{_COOKIE}={value}; HttpOnly; SameSite=Strict; Path=/{secure}'


def read_cookie(raw):
    try:
        token, signature = SimpleCookie(raw)[_COOKIE].value.rsplit('.', 1)
        if hmac.compare_digest(_sign(token), signature):
            account_id, expiry, _ = token.split('.')
            if account_id in DEMO_PROFILES and int(expiry) > time.time():
                return account_id
    except (CookieError, KeyError, ValueError, TypeError):
        pass
    return None
