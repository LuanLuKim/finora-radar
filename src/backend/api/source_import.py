"""Stage multiple exports as one merchant release with a reproducible, signed preview."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date, datetime, time, timezone

from backend.common.canonical import canonical_json, sha256_hex
from backend.data_integration.coverage import record_day
from backend.data_integration.merchant_files import (
    BTC_PROFILE, LABELS, SOURCES, VIETNAM, PaymentNotifications, RefundIndex, build_row, folded, guess, mapping_key, matches,
    read_table, schema, to_fields)
from backend.data_integration.models import CoverageStatus, SourceArtifact, Window
from backend.data_integration.snapshot import seal
from backend.data_integration.workbooks import MAX_FILE_BYTES, read_sheets
from backend.financial_intelligence.model import IntegrityFailure
from backend.governance.authz import require
from backend.policy_catalog import build_policy
from backend.shared_state.errors import DatabaseUnavailable, VersionConflict
from backend.shared_state.locking import merchant_lock

from .column_mapping import propose_columns
from .pipeline import evaluate_snapshot, publication_body
from .receipts import _project

_KEY = secrets.token_bytes(32)

# Additional unambiguous export labels. Manual and saved mappings keep their original headers.
_AUTO_LABELS = {
    folded(alias): key for key, aliases in {
        'merchant_id': ('store code', 'mã gian hàng', 'mã điểm bán'),
        'order_id': ('order no', 'mã đơn bán hàng', 'số đơn hàng'),
        'order_time': ('order date', 'ngày đặt hàng', 'thời điểm đặt hàng'),
        'channel_code': ('sales channel', 'kênh bán hàng', 'kênh bán'),
        'statement_line_id': ('bank transaction id', 'mã giao dịch ngân hàng'),
        'booking_date': ('ngày vào sổ', 'ngày ghi nhận giao dịch'),
        'amount_vnd': ('transaction amount', 'transaction amount vnd', 'số tiền giao dịch vnd'),
        'payment_id': ('payment reference id', 'mã giao dịch thanh toán'),
        'method_code': ('payment method', 'phương thức thanh toán'),
        'provider_code': ('provider id', 'mã đối tác'),
        'tracking_no': ('tracking number', 'số vận đơn'),
        'cod_amount_vnd': ('cod amount', 'số tiền thu hộ'),
        'updated_at': ('last updated', 'ngày cập nhật', 'cập nhật lần cuối'),
    }.items() for alias in aliases
}


def _auto_headers(headers):
    return [_AUTO_LABELS.get(folded(h), h) for h in headers]


def _detect_source(headers):
    """Classify only complete, unique schemas. Use partial matches solely for a safe error message."""
    candidates, problems = [], []
    for source, name in SOURCES.items():
        fields = schema(source)
        columns = {f['key']: matches(f['key'], f['label'], headers) for f in fields}
        present = {key for key, indices in columns.items() if indices}
        required = {f['key'] for f in fields if f['required']}
        if source == 'bank_statement' and present & {'credit_vnd', 'debit_vnd'}:
            required.discard('amount_vnd')
            required.update(('credit_vnd', 'debit_vnd'))
        missing = [f['label'] for f in fields if f['key'] in required - present]
        if missing:
            problems.append((len(present), f'{name} thiếu cột {", ".join(missing[:3])}.'))
        else:
            candidates.append((source, fields, columns))
    if not candidates:
        problems.sort(reverse=True)
        if problems[0][0] > problems[1][0]:
            raise ValueError(problems[0][1])
        raise ValueError('Không nhận diện được loại dữ liệu. Kiểm tra tiêu đề và các cột bắt buộc.')
    if len(candidates) != 1:
        names = ', '.join(SOURCES[s] for s, _, _ in candidates[:2])
        raise ValueError(f'Tiêu đề khớp nhiều loại dữ liệu ({names}). Tách riêng từng loại trước khi nhập.')
    source, fields, columns = candidates[0]
    mapping = {}
    for field in fields:
        key = field['key']
        if indices := columns[key]:
            if len(indices) > 1 or indices[0] in mapping.values():
                raise ValueError(f"{SOURCES[source]} có cột trùng nghĩa. Chỉ giữ một cột {field['label']}.")
            mapping[key] = indices[0]
    validate_mapping(dict(source=source, mapping=mapping), headers)
    return source, mapping


def inspect_auto(api, mid, item):
    """Use only the checked file headers and the current cut. No inferred shop or saved/AI mapping."""
    if not isinstance(item, dict) or set(item) != {'data'} or not isinstance(item['data'], str):
        raise ValueError('Chỉ gửi một tệp Excel hoặc CSV để nhận diện tự động.')
    try:
        raw = base64.b64decode(item['data'], validate=True)
    except ValueError as exc:
        raise ValueError('Không đọc được tệp. Kiểm tra định dạng Excel hoặc CSV.') from exc
    if not 0 < len(raw) <= MAX_FILE_BYTES:
        raise ValueError('Mỗi tệp phải có dữ liệu và không vượt quá 2 MB.')
    sheet = None
    if raw.startswith(b'PK'):
        # Allow cover sheets, never silently choose one of several merchant tables.
        pages = [name for name, rows in read_sheets(raw).items()
                 if matches('merchant_id', LABELS['merchant_id'], _auto_headers(rows[0]))]
        if not pages:
            raise ValueError('Thiếu cột Mã cửa hàng ở dòng tiêu đề đầu tiên của trang tính.')
        if len(pages) != 1:
            raise ValueError('Có nhiều trang tính chứa mã cửa hàng. Tách từng bảng thành một tệp riêng.')
        sheet = pages[0]
    # The adapter requires a supported source before parsing, but table decoding
    # and header checks are identical for all sources. Classify only after reading.
    headers, rows, _ = read_table(dict(item, source=next(iter(SOURCES)), sheet=sheet))
    headers = _auto_headers(headers)
    if not matches('merchant_id', LABELS['merchant_id'], headers):
        raise ValueError('Thiếu cột Mã cửa hàng. Hãy xuất lại tệp kèm mã cửa hàng cho từng dòng.')
    if not rows:
        raise ValueError('Tệp chỉ có tiêu đề. Cần ít nhất một dòng dữ liệu để nhập bổ sung.')
    source, mapping = _detect_source(headers)
    ctx, release = api.binding(mid)
    head = api.db.active_release(mid)
    if (ctx.merchant_id != mid or release.merchant_id != mid or not release.may_activate
            or not head or head['release_id'] != release.release_id
            or head['snapshot_digest'] != ctx.snapshot.snapshot_digest):
        raise VersionConflict('stale source')
    count = 0
    spec = BTC_PROFILE.spec(source)
    for line, row in enumerate(rows, 2):
        if not any(row):
            continue
        try:
            to_fields(spec, mapping, row, mid, ctx.as_of)
        except ValueError as exc:
            raise ValueError(f'Dòng {line}. {exc}') from exc
        count += 1
    return dict(source=source, name=SOURCES[source], mapping=mapping, sheet=sheet, count=count,
                cutoff=ctx.as_of_date.isoformat(), release_id=release.release_id)


def automatic_import(api, mid, principal, body, operation):
    """Rebuild a single supplement from its bytes each time. Never accept caller-selected options."""
    fields = {'auto', 'file'}
    if operation != 'inspect':
        fields.add('release_id')
    if operation == 'apply':
        fields.add('preview_id')
    if body.get('auto') is not True or set(body) != fields:
        raise ValueError('Tệp tự động không nhận thiết lập ghép cột, chỉnh sửa hoặc xác nhận kỳ.')
    result = inspect_auto(api, mid, body['file'])
    if operation == 'inspect':
        return dict(merchant_id=mid, **result)
    if body['release_id'] != result['release_id']:
        raise VersionConflict('stale preview')
    item = dict(body['file'], **{key: result[key] for key in ('source', 'sheet', 'mapping')})
    staged = dict(files=[item], cutoff=result['cutoff'], release_id=result['release_id'],
                  preview_id=body.get('preview_id'))
    return publish_files(api, mid, principal, staged, operation == 'apply', automatic=True)


def inspect_file(api, mid, body):
    item = body['file']
    headers, rows, sheets = read_table(item)
    source = item['source']
    entry = api.db.get_artifact(mid, 'Z1', 'column_mapping', mapping_key(source, headers))
    mapping = dict(entry['payload']['columns']) if entry else guess(source, headers)
    suggested, guard = {}, None
    if body.get('suggest') is True:
        suggested, guard = propose_columns(source, headers, mapping)
    cov = api.binding(mid)[0].snapshot.coverage.get(source)
    through = cov.usable_window.end if cov and cov.usable_window and cov.status == CoverageStatus.COMPLETE else None
    return dict(headers=headers, count=len(rows), sheets=sheets, fields=schema(source),
                complete_through=through.isoformat() if through else None,
                mapping={**mapping, **suggested}, suggested=list(suggested), guard=guard, saved=bool(entry))


def validate_mapping(item, headers):
    source = item['source']
    mapping = item['mapping']
    fields = schema(source)
    required = {f['key'] for f in fields if f['required']}
    if (not isinstance(mapping, dict) or any(type(i) is not int or i < 0 or i >= len(headers)
                                            for i in mapping.values())
            or len(set(mapping.values())) != len(mapping)
            or set(mapping) - {f['key'] for f in fields}):
        raise ValueError('Kiểm tra lại tên trường và cột bị chọn hai lần.')
    known = guess(source, headers)
    if source == 'bank_statement' and {'credit_vnd', 'debit_vnd'} & mapping.keys():
        if 'amount_vnd' in mapping or not {'credit_vnd', 'debit_vnd'} <= mapping.keys():
            raise ValueError('Chọn một cột số tiền có dấu hoặc ghép đủ hai cột ghi có và ghi nợ.')
        required.discard('amount_vnd')
    if item.get('bind_shop') is True and 'merchant_id' not in known:
        required.discard('merchant_id')
    if 'merchant_id' in known and mapping.get('merchant_id') != known['merchant_id']:
        raise ValueError('Phải sử dụng cột mã cửa hàng trong tệp.')
    if required - mapping.keys():
        raise ValueError('Chưa ghép đủ các cột bắt buộc.')
    return mapping


def _effective(record, existing, table, column, ids, correction):
    if existing and record != existing:
        if not correction:
            raise ValueError('Mã đã tồn tại nhưng dữ liệu khác. Kiểm tra nguồn hoặc chọn bản điều chỉnh.')
        if table == 'refunds' and any(existing.get(k) != record.get(k)
                                      for k in ('payment_id', 'provider_refund_id')):
            raise ValueError('Không được đổi giao dịch hoặc mã hoàn đối tác đã ghi nhận.')
        if table in ('payments', 'sales_orders') and any(
            existing.get(k) != record.get(k) for k in ('order_id','channel_code','provider_code','provider_txn_id')
        ):
            raise ValueError('Không được chuyển giao dịch đã ghi nhận sang đơn hoặc kênh khác.')
    if column and record.get(column) not in ids:
        raise ValueError('Không thấy mã đơn hoặc mã lô trong dữ liệu cửa hàng. Nhập cùng tệp nguồn liên quan.')
    return 'duplicate' if record == existing else 'update' if existing else 'add'


def _snapshot(ctx, head, files, cutoff, sha, received, channel=None):
    snap = ctx.snapshot
    mid = snap.merchant_id
    artifact = SourceArtifact(f'imports/{sha}.json', sha, '', 0, f'IMP-{mid}-{sha}', received)
    tables, coverage, mappings = dict(snap.collections), dict(snap.coverage), []
    summary, errors, seen = [], [], {}
    order = ['sales_orders','payments','refunds','cod_shipments','settlements','settlement_lines',
             'bank_statement','cash_drawer_daily','ar_subledger']
    for n, item in sorted(enumerate(files, 1), key=lambda pair:order.index(pair[1]['source'])):
        source = item['source']
        spec = BTC_PROFILE.spec(source)
        headers, rows, _ = read_table(item)
        mapping = validate_mapping(item,headers)
        mappings.append(dict(key=mapping_key(source,headers), source=source, columns=sorted(mapping.items())))
        by_id = {r.key:r for r in tables.get(source, ())}
        notifications = PaymentNotifications(by_id.values(), mid) if source == 'payments' else None
        refunds = (RefundIndex(mid, tables.get('payments', ()), by_id.values()) if source == 'refunds' else None)
        replays = []
        def bank_key(r):
            return (r.get('bank_ref'), r.get('amount_vnd'), r.get('booking_date'))

        bank_entries = defaultdict(set)
        if source == 'bank_statement':
            for existing in by_id.values():
                bank_entries[bank_key(existing)].add(existing.key)
        parent, column = {'payments': ('sales_orders','order_id'), 'cod_shipments': ('sales_orders','order_id'),
                          'ar_subledger': ('sales_orders','order_id'),
                          'settlement_lines': ('settlements','settlement_id')}.get(source, ('',None))
        ids = {r.key for r in tables.get(parent,()) if r.merchant_id == mid}
        counts = Counter()
        changes = []
        for line, row in enumerate(rows, 2):
            if not any(row):
                continue
            try:
                if 'merchant_id' not in mapping:
                    current = {**mapping, 'merchant_id':len(row)}
                    row = [*row,mid]
                else:
                    current = mapping
                fields = to_fields(spec,current,row,mid,cutoff)
                if refunds:
                    fields['payment_id'] = refunds.aliases.get(fields['payment_id'], fields['payment_id'])
                key = '|'.join(str(fields[k]) for k in spec.key_fields)
                old = by_id.get(key)
                record = build_row(spec,fields,mid,sha,f'file:{n}:row:{line}',old)
                if (source,key) in seen and record.fields != seen[source,key].fields:
                    raise ValueError('Các dòng trùng mã có số liệu khác nhau.')
                action = _effective(record,old,source,column,ids,item.get('correction') is True)
                if refunds and refunds.check(record):
                    seen[source,key] = record
                    counts['duplicate'] += 1
                    continue
                if notifications:
                    original = notifications.check(record)
                    if action == 'add':
                        canonical = notifications.bind_alias(key, by_id[original.key] if original else None)
                        if canonical:
                            by_id[canonical.key] = canonical
                    if action == 'duplicate' or (original and action == 'add'):
                        seen[source,key] = record
                        counts['duplicate'] += 1
                        if len(replays) < 40:
                            replays.append(dict(line=line, order_id=record.get('order_id'),
                                                payment_id=(original or old).key,
                                                provider_txn_id=record.get('provider_txn_id')))
                        continue
                if source == 'bank_statement':
                    identity = bank_key(record)
                    if identity[0] and bank_entries[identity] - {key}:
                        raise ValueError('Trùng tham chiếu, ngày và số tiền với dòng sao kê khác.')
                    if old:
                        bank_entries[bank_key(old)].discard(key)
                    bank_entries[identity].add(key)
                if action == 'update' and len(changes)<40:
                    delta = {k:[str(old.get(k) if old.get(k) is not None else '—'),str(v if v is not None else '—')] for k,v in fields.items()
                             if old.get(k) != v and k.endswith('_vnd')}
                    changes.append(dict(line=line,key=key,amounts=delta))
                seen[source,key] = by_id[key] = record
                counts[action] += 1
            except ValueError as exc:
                counts['error'] += 1
                if channel or len(errors) < 60:
                    errors.append(dict(file=n,line=line,message=str(exc)))
        summary.append(dict(file=n, source=source, counts=dict(counts), changes=changes))
        if replays:
            summary[-1]['payment_replays'] = replays
        tables[source] = tuple(sorted(by_id.values(),key=lambda rec:rec.key))
        cov = coverage.get(source)
        complete = item.get('complete') is True
        if not rows and not (complete and item.get('empty_period') is True):
            raise ValueError('Tệp chỉ có tiêu đề. Xác nhận kỳ không phát sinh và đã xuất đủ dữ liệu trước khi nhập.')
        if complete and not (cov and cov.usable_window and cov.status == CoverageStatus.COMPLETE):
            raise ValueError('Nguồn chưa có kỳ gốc đầy đủ. Chỉ có thể nhập bổ sung từng chứng từ.')
        if cov:
            days = [day for r in by_id.values() if (day:=record_day(r,spec))]
            updated = replace(cov,rows_seen=cov.rows_seen+sum(counts.values()),rows_accepted=cov.rows_accepted+counts['add'],
                              rows_duplicate=cov.rows_duplicate+counts['duplicate'],
                              observed_min=min(days, default=None),observed_max=max(days, default=None))
            if cov.status == CoverageStatus.NOT_APPLICABLE and counts['add']:
                updated = replace(updated, expected=True,status=CoverageStatus.PARTIAL,attested_complete=False,
                                  usable_window=None,reasons=('SUPPLEMENT_ONLY',))
            through = cutoff.date()
            if complete and 'complete_through' in item:
                through = date.fromisoformat(item['complete_through'])
                if through > cutoff.date() or through < cov.usable_window.end:
                    raise ValueError('Ngày đủ nguồn nằm ngoài khoảng xác nhận.')
            if complete and through > cov.usable_window.end:
                if not rows and any(cov.usable_window.end < day <= through for day in days):
                    raise ValueError('Kỳ này đã có dữ liệu. Hãy nhập bản xuất đầy đủ để xác nhận.')
                window = Window(cov.usable_window.start,through)
                updated = replace(updated,usable_window=window,declared_window=window,attested_complete=True)
                summary[-1].update(confirmed_from=cov.usable_window.end.isoformat(), confirmed_until=through.isoformat())
            coverage[source] = updated
    changed = any(s['counts'].get('add') or s['counts'].get('update') or s.get('confirmed_until') for s in summary)
    if channel:
        changed |= cutoff.date()!=ctx.as_of_date
        for name, expected in channel.coverage.items():
            actual = coverage[name]
            new = replace(expected, rows_seen=actual.rows_seen, rows_accepted=actual.rows_accepted,
                          rows_duplicate=actual.rows_duplicate, observed_min=actual.observed_min,
                          observed_max=actual.observed_max)
            changed |= new!=actual
            coverage[name] = new
    if errors or not changed:
        return None, summary, errors, mappings
    base = head['snapshot_version']
    return replace(snap, collections=tables, coverage=coverage, source_cutoff=cutoff.date(),
                   base_version=base,snapshot_version=base+1, artifacts=(*snap.artifacts,artifact)),summary,errors,mappings


def _impact(before, after, old_snapshot, new_snapshot):
    def amounts(release, snapshot):
        cash = Counter()
        aliases = {link.source.key for link in release.links if link.relation == 'payment->payment'}
        for payment in snapshot.records('payments'):
            if (payment.get('method_code') == 'CASH' and payment.get('status') == 'success'
                    and payment.key not in aliases):
                cash[payment.get('order_id')] += payment.get('amount_vnd') or 0
        fields = ('money_state', 'primary_code', 'books_state', 'open_exposure_vnd',
                  'attributed_receipt_vnd', 'customer_refund_gross_vnd', 'transit_vnd')
        return {o.order_id: dict({k: getattr(o, k) for k in fields}, cash_collected_vnd=cash[o.order_id])
                for o in release.orders}
    initial = amounts(before, old_snapshot)
    final = amounts(after, new_snapshot)
    return [dict(order_id=key, before=initial.get(key), after=row)
            for key, row in final.items() if initial.get(key) != row]


def publish_files(api,mid,principal,body,apply, *, automatic=False, channel=None, checkpoint=None):
    actor = principal.account_id
    files = body['files']
    if not isinstance(files,list) or not (0 if channel else 1)<=len(files)<=12 or any(
            not isinstance(f,dict) or f.get('source') not in SOURCES for f in files):
        raise ValueError('Chọn từ 1 đến 12 tệp nguồn.')
    cut = date.fromisoformat(body['cutoff'])
    details = dict(merchant_id=mid,files=files,cutoff=cut)
    if channel:
        from .channel_import import commit
        details.update(channel=channel.channel_id, simulated=True, fetched_at=channel.fetched_at,
                       state_version=channel.version, versions=channel.state['versions'][channel.channel_id])
    bundle = canonical_json(details)
    sha = sha256_hex(bundle)
    with api._lock:
        ctx,release = api.binding(mid)
        head = api.db.active_release(mid)
        if not head or head['release_id'] != release.release_id or head['snapshot_digest'] != ctx.snapshot.snapshot_digest:
            raise VersionConflict('stale source')
        if automatic and body['release_id'] != release.release_id:
            raise VersionConflict('stale preview')
        saved = api.db.get_artifact(mid,'Z1','source_bundle',sha)
        if not channel and saved and (not apply or (saved['payload']['actor']==actor and
                                     saved['payload']['preview_id']==body.get('preview_id') and body.get('confirm') is True)):
            pending = False
            if apply and saved['payload']['release_id'] == release.release_id:
                with merchant_lock(mid):
                    pending = not _project(api, mid, ctx, release)
            return dict(duplicate=True, applied=False, can_apply=False, summary=[], errors=[], changes=[],
                        merchant_id=mid, release_id=release.release_id, projection_pending=pending)
        if body['release_id'] != release.release_id:
            raise VersionConflict('stale preview')
    if cut < ctx.as_of_date or cut > max(ctx.as_of_date,datetime.now(VIETNAM).date()):
        raise ValueError('Ngày chốt không được lùi hoặc vượt ngày hiện tại.')
    cutoff = ctx.as_of if cut == ctx.as_of_date else datetime.combine(cut,time(23,59,59),VIETNAM)
    now = datetime.now(timezone.utc)
    if not channel and any(f.get('complete') for f in files):
        from backend.data_integration.channels.state import load
        registered = load(api.db,mid)[1].get('required',{})
        if any(f.get('complete') and any(f['source'] in sources for sources in registered.values()) for f in files):
            raise ValueError('Kênh đang quản lý độ phủ. Tệp thiếu xác nhận tài khoản chỉ được nhập bổ sung.')
    snap, summary, errors, mappings = _snapshot(ctx,head,files,cutoff,sha,now,channel)
    response = dict(merchant_id=mid,release_id=release.release_id,applied=False,can_apply=False,
                    duplicate=not errors and snap is None,summary=summary,errors=errors,changes=[])
    if automatic and apply and not snap:
        raise VersionConflict('no applicable preview')
    if not snap:
        if channel and not errors:
            commit(api,mid,actor,head,channel,None,checkpoint)
        return response
    if automatic and (errors or len(summary) != 1 or not summary[0]['counts'].get('add')
                      or set(summary[0]['counts']) - {'add', 'duplicate'}):
        raise VersionConflict('manual review required')
    artifact = replace(snap.artifacts[-1],size=len(bundle.encode()),
                       md5=hashlib.md5(bundle.encode(),usedforsecurity=False).hexdigest())
    snap.artifacts = (*snap.artifacts[:-1],artifact)
    try:
        result = evaluate_snapshot(replace(ctx, snapshot=seal(snap),policy=build_policy(snap),as_of=cutoff))
    except (IntegrityFailure,KeyError,TypeError,ValueError,ArithmeticError,AttributeError) as exc:
        raise ValueError('Chưa đủ dữ liệu nhất quán để đối soát. Kiểm tra lại hợp đồng, phương thức, ngày và số tiền.') from exc
    changes = _impact(release, result.release, ctx.snapshot, snap)
    proof = [head,actor,sha,result.release.release_id,changes]
    if automatic:
        proof.append('auto-supplement-v1')
    token = hmac.digest(_KEY,canonical_json(proof).encode(),'sha256').hex()
    response.update(can_apply=True,preview_id=token,changes=changes,
                    incomplete=[key for key in SOURCES if (cov:=snap.coverage.get(key)) and cov.expected and
                                (not cov.usable_window or cov.usable_window.end < cut or not cov.attested_complete)])
    if not apply:
        return response
    if not channel and ((not automatic and body.get('confirm') is not True) or not isinstance(body.get('preview_id'),str) or not hmac.compare_digest(
            body['preview_id'].encode(),token.encode())):
        raise VersionConflict('preview mismatch')
    receipt = dict(merchant_id=mid,actor=actor,receipt_id=artifact.receipt_id,sha256=sha,bundle=bundle,
                   mappings=mappings,received_at=now.isoformat(),preview_id=token,base_release_id=release.release_id,
                   base_snapshot_digest=head['snapshot_digest'],release_id=result.release.release_id,
                   snapshot_version=snap.snapshot_version,changes=summary)
    with api._lock,merchant_lock(mid):
        if automatic:
            current = api.principal(actor)
            if not current.explicit or current.account_id != actor:
                raise PermissionError('named principal required')
            require(current, mid, 'investigate')
        if api.binding(mid)[1].release_id != release.release_id:
            raise VersionConflict('stale preview')
        try:
            if channel:
                receipt.update(channel_import=True)
                commit(api,mid,actor,head,channel,publication_body(result,head,receipt),checkpoint)
            else:
                api.db.publish(mid, publication_body(result, head, receipt))
        except (VersionConflict,DatabaseUnavailable):
            api._releases.pop(mid,None)
            api._index.clear()
            raise
        api._releases[mid]=result
        api._index[mid]=api._entry(result.view)
        api._order_facts.pop(mid,None)
        response.update(can_apply=False,applied=True,release_id=result.release.release_id,
                        projection_pending=not _project(api,mid,result.context,result.release,previous=release))
    return response
