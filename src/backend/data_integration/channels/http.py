"""Bounded loopback HTTP. No redirects, ambient proxies, browser configuration or provider access."""
from datetime import timedelta
from http.client import HTTPConnection, HTTPException
import json
import time
from urllib.parse import urlencode, urlsplit

from ..merchant_files import VIETNAM
from . import Batch


class Fetch:
    """Per-fetch retry budget shared by all windows, pages and endpoints."""
    def __init__(self, channel):
        self.channel = channel
        self.deadline = time.monotonic() + channel.budget
        self.refreshed = False

    def get(self, path, **params):
        channel = self.channel
        query = urlencode(dict(shop_id=channel.merchant_id, **params))
        failures = 0
        while True:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('channel deadline')
            connection = HTTPConnection('127.0.0.1', channel.port, timeout=min(channel.timeout, remaining))
            try:
                connection.request('GET', path + '?' + query, headers=channel.headers(path, params))
                response = connection.getresponse()
                if response.status == 401 and not self.refreshed:
                    self.refreshed = True
                    channel.token = channel.refresh()
                    continue
                if response.status == 200:
                    raw = response.read(4*1024*1024+1)
                    if time.monotonic() > self.deadline:
                        raise TimeoutError('channel deadline')
                    if len(raw) > 4*1024*1024:
                        raise ValueError('oversized page')
                    return json.loads(raw)
                if response.status not in (429, 500):
                    raise OSError(f'channel HTTP {response.status}')
                delay = int(response.getheader('Retry-After', '1')) if response.status == 429 else None
            except (TimeoutError, ConnectionError, HTTPException):
                delay = None
            finally:
                connection.close()
            if delay is None:
                delay = min(.05 * (2**failures), .5)
            failures += 1
            if time.monotonic() + delay >= self.deadline:
                raise TimeoutError('channel deadline')
            if failures > 3:
                raise OSError('channel retries exhausted')
            time.sleep(max(0, delay))


class Connector:
    simulated = True

    def __init__(self, url, merchant_id, token, *, start, late_days=0, overlap_days=3, timeout=.6,
                 budget=15, refresh=None):
        parsed = urlsplit(url)
        if not parsed.port or url != f'http://127.0.0.1:{parsed.port}':
            raise ValueError('loopback channel required')
        if not merchant_id or not token or start.tzinfo is None or min(late_days, overlap_days) < 0:
            raise ValueError('missing channel configuration')
        self.port = parsed.port
        self.merchant_id = merchant_id
        self.token = token
        self.start = start
        self.late_days = late_days
        self.overlap_days = overlap_days
        self.budget = budget
        self.timeout = timeout
        # A one-shot simulated expiry can reissue the same bearer. Caller may supply a rotating credential.
        self.refresh = refresh or (lambda: self.token)

    def headers(self, path, params):
        return {'Authorization': 'Bearer ' + self.token}

    def fetch(self, cursor, until, *, observed_at=None):
        if until.tzinfo is None or until < self.start:
            raise ValueError('bad channel time')
        if cursor and (set(cursor) != {'until','shop','channel'} or cursor['shop'] != self.merchant_id
                       or cursor['channel'] != self.channel_id or type(cursor['until']) is not int):
            raise ValueError('unrecognized cursor')
        end = int(until.timestamp())
        if cursor.get('until', 0) > end:
            raise ValueError('cursor is in the future')
        begin = max(int(self.start.timestamp()), cursor.get('until', 0) - 86400 * self.overlap_days)
        tables = {s: [] for s in self.sources}
        versions = {}
        seen = {}
        try:
            for table, stamp, key, row in self.read(Fetch(self), begin, end):
                if type(stamp) is not int or not begin <= stamp <= end or row['merchant_id'] != self.merchant_id:
                    raise ValueError('row outside requested scope')
                if not isinstance(key, str) or not key or '|' in key:
                    raise ValueError('bad source key')
                name = table + '|' + key
                if name in versions and versions[name] > stamp:
                    continue
                if name not in versions or versions[name] < stamp:
                    seen[name] = []
                    versions[name] = stamp
                if row not in seen[name]:
                    seen[name].append(row)  # competing rows of one version must reach review
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError('incomplete channel response') from exc
        for name, rows in seen.items():
            tables[name.split('|', 1)[0]].extend(rows)
        observed_at = observed_at or until
        if observed_at.tzinfo is None or observed_at < until:
            raise ValueError('Invalid observation clock')
        through = min(until.astimezone(VIETNAM).date(),
                      observed_at.astimezone(VIETNAM).date() - timedelta(days=1+self.late_days))
        next_cursor = dict(until=end, shop=self.merchant_id, channel=self.channel_id)
        return Batch(tables, next_cursor, through, versions)
