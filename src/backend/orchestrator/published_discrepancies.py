"""Internal, post-publication entry point. D supplies the trusted scope and schedules rechecks.

ERP must first map to the same key/revision namespace. No automatic posting, matching or I/O.
"""
from datetime import datetime

from backend.common.canonical import digest
from backend.data_integration.discrepancy_intake import read

from . import discrepancies as dx, discrepancy_fees
from .assurance import AUTHOR, HEAD, ZONE, _now, _version

from .discrepancy_work import PUBLICATION as KIND

IDENTITY = {'shop_id', 'source_account', 'object_type', 'business_id', 'origin_period'}
ROUTES = ('matched', 'investigate', 'missing_source', 'wait', 'review_change')


def instant(value):
    if not isinstance(value, str) or (at := datetime.fromisoformat(value)).tzinfo is None:
        raise ValueError('Cần thời gian ISO có múi giờ.')
    return at


def _positive(n):
    return type(n) is int and n > 0


def _text(s):
    return isinstance(s, str) and s.isprintable() and s.strip() == s and bool(s)


def _strings(row, fields):
    return isinstance(row, dict) and all(_text(row.get(k)) for k in fields)


def _validate(mid, p, scope):
    if (not _strings(p, ['currency', 'reason', 'evidence_digest']) or p['currency'] != 'VND'
            or not _positive(p.get('schema_version')) or p['schema_version'] != 1
            or not _positive(p.get('revision')) or p.get('disposition') not in ROUTES
            or not _strings(p.get('key'), IDENTITY) or p['key'].keys() != IDENTITY):
        raise ValueError('Khóa hoặc phiên bản v1 không hợp lệ.')
    if p['key']['shop_id'] != mid:
        raise PermissionError('Sai cửa hàng.')
    instant(p.get('as_of'))
    for key in ('due_at', 'next_check_at'):
        if p.get(key) is not None:
            instant(p[key])
    if any(not isinstance(p.get(k), list) for k in ('coverage', 'rules_tried', 'alternatives', 'evidence')):
        raise ValueError('Thiếu danh sách căn cứ v1.')
    sources = set()
    for row in p['coverage']:
        if (not _strings(row, ['source_id']) or type(row.get('complete')) is not bool
                or row['source_id'] in sources):
            raise ValueError('Độ phủ không hợp lệ.')
        sources.add(row['source_id'])
        if row.get('through') is not None or row['complete']:
            instant(row.get('through'))
    for row in p['evidence']:
        if not _strings(row, ['source_id', 'row_id']) or not _positive(row.get('revision')):
            raise ValueError('Thiếu tham chiếu dòng.')
    _validate_amounts(p)
    if not scope['required_sources']:
        raise ValueError('Cần cấu hình nguồn bắt buộc.')
    if scope['period_ref'] is not None and not _text(scope['period_ref']):
        raise ValueError('Mã kỳ không hợp lệ.')
    fee = scope['additional_fee']
    if fee is not None:
        if (not _strings(fee, ['source_id', 'row_id', 'contract_id', 'period_ref'])
                or fee['period_ref'] != scope['period_ref'] or not _positive(fee.get('revision'))
                or not _positive(fee.get('amount_vnd'))
                or not instant(fee.get('effective_from')) <= instant(fee.get('incurred_at'))
                < instant(fee.get('effective_until')) or instant(fee['incurred_at']) > instant(p['as_of'])
                or any((e['source_id'], e['row_id']) == (fee['source_id'], fee['row_id']) for e in p['evidence'])):
            raise ValueError('Không đủ căn cứ phí bổ sung độc lập đúng kỳ.')


def _covered(p, now):
    due = instant(p['due_at']) if p.get('due_at') else None
    cutoff = min(due, now) if due else instant(p['as_of'])
    return {r['source_id'] for r in p['coverage'] if r['complete'] and instant(r['through']) >= cutoff}


def _validate_amounts(p):
    fields = ('expected_vnd', 'received_vnd', 'allocated_vnd', 'open_vnd')
    if any(k not in p or (p[k] is not None and type(p[k]) is not int) for k in fields):
        raise ValueError('Cần đủ trường tiền v1, số đã biết phải là VND nguyên đồng.')
    expected, received, allocated, gap = (p[k] for k in fields)
    if (received is None) != (allocated is None):
        raise ValueError('Số nhận và phân bổ phải cùng có căn cứ.')
    if received is None and ('bank_statement' in _covered(p, instant(p['as_of']))
                             or any(e.get('allocated_vnd') is not None for e in p['evidence'])):
        raise ValueError('Số nhận chưa biết mâu thuẫn với sao kê hoặc phân bổ.')
    if expected is None or allocated is None:
        if gap is not None or p['disposition'] == 'matched' or not p['evidence']:
            raise ValueError('Thiếu căn cứ xác định chênh lệch.')
    elif expected - allocated != gap:
        raise ValueError('Số còn mở không khớp phần đã phân bổ.')


def _route(p, scope, now):
    due = instant(p['due_at']) if p.get('due_at') else None
    complete = _covered(p, now)
    missing = sorted(set(scope['required_sources']) - complete)
    route = p['disposition']
    if route == 'matched' and (p['open_vnd'] or not p['evidence']):
        route = 'review_change'
    if route in ('matched', 'wait') and (missing or p['open_vnd'] is None):
        route = 'missing_source'
    if route == 'wait' and due and now >= due:
        route = 'investigate' if p['open_vnd'] else 'review_change'
    dates = [x for x in (p.get('next_check_at'), p.get('due_at')) if x and instant(x) > now]
    if route == 'wait' and not dates:
        route = 'review_change'
    check = min(dates, key=instant) if dates and (missing or route in ('missing_source', 'wait')) else None
    return dict(route=route, missing=missing, check_at=check,
                unallocated_vnd=None if p['received_vnd'] is None else p['received_vnd'] - p['allocated_vnd'])


def _case(rows, record, cid, state, actor):
    p, scope = record['publication'], record['scope']
    key = p['key']
    if p['open_vnd'] is None:
        # Keep the existing team and history. Only a new quantified intake can resume settlement.
        prior = dx._summary(rows)
        current = dict(prior['case'], expected_amount=p['expected_vnd'], received_amount=p['allocated_vnd'],
                       external_version=p['revision'], as_of=p['as_of'], period_ref=scope['period_ref'],
                       evidence_refs=[e['row_id'] for e in p['evidence']], order_ids=scope['order_ids'])
        summary = dict(prior, **record, case=current, result=None, fee_check=None, received_by=actor,
                       engine_release_id=record['release_id_seen'], open_leads=[], missing_order_ids=[])
        if prior['status'] in ('APPROVED', 'REOPENED'):
            summary.update(status='REOPENED', reopened_by=[f"publication/{p['revision']}", p['reason']])
        else:
            summary['status'] = 'PENDING'
        return dict(case_id=cid, actor=actor, at=_now(), publication=p, summary=summary)
    # The MEI gap is the unallocated obligation, never all bank receipts in the period.
    data = read(dict(source_system='published', external_case_id=key['business_id'],
                     external_version=p['revision'], basis='net', currency='VND', channel=key['source_account'],
                     expected_amount=p['expected_vnd'], received_amount=p['allocated_vnd'], as_of=p['as_of'],
                     evidence_refs=[e['row_id'] for e in p['evidence']], order_ids=scope['order_ids']))
    data['period_ref'] = scope['period_ref']
    change = dict(case_id=cid, actor=actor, at=_now(), received_by=actor, intake=data, events=[], scope=scope,
                  engine=dict(release_id=state['release'].release_id), publication=p)
    discrepancy_fees.refresh(rows, change, data, state)
    dx._recompute(rows, change, [f"publication/{p['revision']}", record['route'], p['reason']])
    change['summary'].update(record, case_id=cid)
    return change


def _save(store, state, key, prior, record, actor):
    mid = state['ctx'].merchant_id
    record['release_id_seen'] = state['release'].release_id
    cid = 'DX-' + key
    version = prior['version'] if prior else 0
    quantified = record['publication']['open_vnd'] is not None
    if record['case_id'] or (quantified and record['route'] in ('investigate', 'review_change', 'quarantine')):
        record['case_id'] = cid
        rows = dx._changes(store, mid, cid)
        change = _case(rows, record, cid, state, actor)
        store.put(ZONE, dx.CHANGE, mid, f'{cid}/{len(rows)+1:012d}', change, AUTHOR, 0)
    store.put(ZONE, KIND, mid, key, record, AUTHOR, version)
    store.put(ZONE, HEAD, mid, 'current', dict(kind=KIND, key=key), AUTHOR, _version(store, mid))
    store.audit(mid, actor, KIND, cid, dict(revision=record['revision'], route=record['route']))
    return dict(record, existing=False)


def receive(store, state, packet, *, required_sources, period_ref=None, origin='A', order_ids=(),
            additional_fee=None, contributor=None, contributors=()):
    """Consume a committed full snapshot. Additional fee is an independently verified extra, absent from net.

    Supply only trusted scope from the release. This function is deliberately not an HTTP endpoint.
    """
    mid, release = state['ctx'].merchant_id, state['release']
    if mid != release.merchant_id or origin not in ('A', 'ERP'):
        raise PermissionError('Sai nguồn hoặc cửa hàng.')
    if (contributor is not None and not _text(contributor)) or not all(map(_text, contributors)):
        raise ValueError('Cần mã tài khoản người cung cấp.')
    if (not isinstance(required_sources, (tuple, list, set, frozenset)) or
            not isinstance(order_ids, (tuple, list, set, frozenset)) or
            not all(_text(k) for k in (*required_sources, *order_ids))):
        raise ValueError('Cần danh sách nguồn và đơn.')
    scope = dict(required_sources=sorted(set(required_sources)), period_ref=period_ref,
                 order_ids=sorted(set(order_ids)), additional_fee=additional_fee)
    _validate(mid, packet, scope)
    key, rev = digest(packet['key']), packet['revision']
    actor = contributor or 'system/' + origin
    mark = digest([packet, scope])
    with store.transaction(mid):
        store.require_active_release(mid, release.release_id)
        entry = store.get_entry(ZONE, KIND, mid, key)
        old = entry['payload'] if entry else {}
        if old and rev <= old['revision']:
            stale = rev < old['revision']
            if (not stale and old['fingerprint'] == mark and old['release_id_seen'] != release.release_id):
                return _save(store, state, key, entry, dict(old), actor)
            if stale or old['fingerprint'] == mark or old['route'] == 'quarantine':
                store.audit(mid, actor, 'publication_ignored', 'DX-' + key,
                            dict(revision=rev, input_digest=mark, stale=stale))
                return dict(old, existing=True)
            record = dict(old, route='quarantine', check_at=None, conflict=dict(publication=packet, scope=scope))
        else:
            record = dict(publication=packet, scope=scope, revision=rev, fingerprint=mark, origin=origin,
                          first_seen=old.get('first_seen', packet['as_of']), case_id=old.get('case_id'),
                          **_route(packet, scope, instant(packet['as_of'])))
        record['contributors'] = sorted(set(old.get('contributors', [])) | set(contributors) | ({contributor} if contributor else set()))
        return _save(store, state, key, entry, record, actor)


def recheck(store, state, now):
    """Explicit clock tick. Never extend coverage by the passage of time."""
    at, mid = instant(now), state['ctx'].merchant_id
    if mid != state['release'].merchant_id:
        raise PermissionError('Sai cửa hàng.')
    out = []
    with store.transaction(mid):
        store.require_active_release(mid, state['release'].release_id)
        for entry in store.list(ZONE, KIND, mid):
            record = entry['payload']
            if record['release_id_seen'] != state['release'].release_id:
                continue  # D must republish the current snapshot before advancing its clock.
            if record.get('check_at') and instant(record['check_at']) <= at:
                record.update(_route(record['publication'], record['scope'], at))
                out.append(_save(store, state, entry['key'], entry, record, 'system/recheck'))
    return out
