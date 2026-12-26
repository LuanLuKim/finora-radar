"""Merchant-scoped, append-only discrepancy changes. No postings or external actions."""
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime

from backend.common.canonical import digest
from backend.common.discrepancy import money_key
from backend.data_integration.complaint_sources import instant
from backend.data_integration import discrepancy_documents as documents, discrepancy_intake as intake
from backend.governance.authz import require
from backend.investigation import credit_trace, discrepancy_next
from backend.investigation.discrepancy import Event, settle
from backend.shared_state.errors import VersionConflict

from . import discrepancy_evidence, discrepancy_fees, discrepancy_work
from .assurance import ZONE, _commit, _guard, _now, _repeat, _version
from .mei_cases import _text

CHANGE = 'discrepancy_change'
REFUSED = 'discrepancy_refused'
META = {'release_id', 'request_id', 'expected_version'}


class IndependentReviewerRequired(ValueError):
    """A contributor cannot independently review this case."""


class _Refusal(VersionConflict):
    """A reason that can be displayed directly to the reviewer."""


def _case_id(mid, data):
    return 'DX-' + digest([mid, data['source_system'], data['external_case_id']])[:12]


def _changes(store, mid, cid):
    return [r['payload'] for r in store.list(ZONE, CHANGE, mid, cid + '/') if r['payload']['case_id'] == cid]


def _head(store, state):
    mid = state['ctx'].merchant_id
    return dict(merchant_id=mid, release_id=state['release'].release_id, version=_version(store, mid))


def _summary(rows):
    if not rows:
        raise KeyError('unknown discrepancy')
    return rows[-1]['summary']


def overview(store, state, principal=None) -> dict:
    mid = state['ctx'].merchant_id
    if principal is not None:
        require(principal, mid, 'investigate')
    with store.transaction(mid):
        latest = {}
        for item in store.list(ZONE, CHANGE, mid):
            row = item['payload']
            latest[row['case_id']] = row['summary']
        now = _now()
        cases = [dict(r, work=discrepancy_work.work(r, now)) for r in latest.values()
                 if discrepancy_work.visible(r, principal, mid)]
        pending = []
        for entry in store.list(ZONE, discrepancy_work.PUBLICATION, mid):
            item = entry['payload']
            if item['case_id'] or item['route'] == 'matched':
                continue
            packet = item['publication']
            pending.append(dict(key=packet['key'], action=item['route'], reason=packet['reason'],
                                revision=item['revision'], missing=item['missing'], check_at=item['check_at'],
                                open_vnd=packet['open_vnd'], due_at=packet.get('due_at'), group='accounting',
                                first_seen=item['first_seen']))
        return dict(_head(store, state), case_count=len(cases), pending=pending,
                    cases=sorted(cases, key=discrepancy_work.priority))


def case_file(store, state, case_id: str, principal=None) -> dict:
    mid = state['ctx'].merchant_id
    with store.transaction(mid):
        rows = _changes(store, mid, case_id)
        current = _summary(rows)
        if not discrepancy_work.visible(current, principal, mid):
            raise PermissionError('Ngoài nhóm được giao.')
        return dict(current, **_head(store, state), work=discrepancy_work.work(current, _now()),
                    assignments=[r['assignment'] for r in rows if 'assignment' in r],
                    publications=[r['publication'] for r in rows if 'publication' in r],
                    intakes=[r['intake'] for r in rows if 'intake' in r],
                    versions=[r['conclusion'] for r in rows if 'conclusion' in r],
                    fee_evidence=[r['fee_evidence'] for r in rows if 'fee_evidence' in r],
                    documents=[r['document'] for r in rows if 'document' in r],
                    events=[dict(e, digest=digest(e), actor=r['actor'], release_id=r.get('engine', {}).get('release_id'),
                                 note=r.get('notes', {}).get(e['event_id'], ''))
                            for r in rows for e in r.get('events', [])],
                    resolutions=[r['resolution'] for r in rows if 'resolution' in r],
                    decisions=[r['decision'] for r in rows if 'decision' in r],
                    rejections=[dict(a['detail'], at=a['at'], actor=a['actor'])
                                for a in store.audit_trail(mid, case_id) if a['action'] == REFUSED])


def _cause_delta(old, new):
    changes = defaultdict(int)
    for result, sign in ((old, -1), (new, 1)):
        for row in result['by_cause']:
            changes[row['cause']] += sign * row['amount_vnd']
    return {k: v for k, v in changes.items() if v}


def _remaining_events(rows):
    excluded = {r['resolution']['event_digest'] for r in rows if 'resolution' in r}
    return [e for row in rows for e in row.get('events', []) if not excluded or digest(e) not in excluded]


def _recompute(rows, change, triggers):
    previous = _summary(rows) if rows else None
    data = change.get('intake') or previous['case']
    gap = data['expected_amount'] - data['received_amount']
    events = [Event(**e) for e in _remaining_events([*rows, change])]
    wanted = set(data['order_ids'])
    events = [e for e in events if not e.order_id or e.order_id in wanted]
    # received_amount is the balance at as_of. A revised intake can absorb earlier credits.
    cutoff = datetime.fromisoformat(data['as_of'])
    included = set(data['evidence_refs'])
    included.update(e.covers for e in events if e.kind == 'credit' and datetime.fromisoformat(e.at) <= cutoff)
    booked = {e.event_id for e in events if e.kind == 'credit' and e.covers in included}
    if 'period_ref' in data:
        period = {d['doc_id']: d.get('period_ref') for r in rows + [change] if (d := r.get('document'))}
        booked.update(e.event_id for e in events if e.kind == 'credit' and period.get(e.doc_id) != data['period_ref'])
    events = [e for e in events if e.event_id not in booked and (e.refers not in booked or e.kind == 'dispute')]
    fee_check = discrepancy_fees.check([*rows, change], data, events)
    if data['basis'] == 'net':
        # An upstream revision can change the basis. Keep the gross evidence in history.
        fees = {e.event_id for e in events if e.cause == 'FEE'}
        events = [e for e in events if e.event_id not in fees and (e.refers not in fees or e.kind == 'dispute')]
    # A net packet already includes ordinary fees. Only an independently
    # scoped extra charge may explain more, and only on its own revision.
    scope = change.get('scope', (previous or {}).get('scope', {}))
    if fee := scope.get('additional_fee'):
        events.append(Event(digest(fee), 'assert', 'FEE', fee['amount_vnd'], 'CONTRACT',
                            fee['incurred_at'], change['at'], covers=fee['row_id'],
                            evidence_ids=(fee['contract_id'], fee['source_id'], fee['row_id'])))
    result = settle(gap, events)
    summary = dict(previous or {}, case_id=change['case_id'], case=data, result=result, fee_check=fee_check, status=result['status'],
                   received_by=change.get('received_by') or previous['received_by'],
                   obligations=change.get('obligations', (previous or {}).get('obligations', [])))
    latest = {r['document']['doc_key']: r['document'] for r in [*rows, change] if 'document' in r}
    engine = next((r['engine'] for r in reversed([*rows, change]) if 'engine' in r), {})
    summary['engine_release_id'] = engine.get('release_id')
    summary['missing_order_ids'] = engine.get('missing_order_ids', [])
    summary['open_leads'] = engine.get('open_leads', []) + [lead for doc in latest.values() for lead in doc['open_leads']]
    if any(d.get('ambiguous') for d in latest.values()):
        result['conflicts'].append('AMBIGUOUS_REVISION')
        summary['status'] = result['status'] = 'CONFLICT'
    if not previous:
        summary.update(version_no=0, last_event_by=None, reopened_by=[])
    if (change.get('events') and 'engine' not in change) or 'document' in change or 'fee_evidence' in change:
        summary['last_event_by'] = change['actor']
    # Compare to the last measured conclusion, skipping revisions with no monetary basis.
    before = next((r['summary']['result'] for r in reversed(rows) if r['summary']['result'] is not None), None)
    if before is None:
        before = settle(gap, ())
    changed_fees = previous and previous.get('fee_check') != fee_check
    if result != before or 'resolution' in change or changed_fees or previous and 'intake' in change:
        summary['version_no'] += 1
        change['conclusion'] = dict(version_no=summary['version_no'], previous=summary['version_no'] - 1,
                                    result=result, fee_check=fee_check, triggers=triggers, at=change['at'], actor=change['actor'],
                                    delta_by_cause=_cause_delta(before, result))
    elif previous:
        summary['status'] = previous['status']
    if previous and previous['status'] == 'APPROVED' and ('conclusion' in change or 'intake' in change):
        summary.update(status='REOPENED', reopened_by=triggers)
    elif previous and previous['status'] == 'REOPENED':
        summary['status'] = 'REOPENED'
    change['summary'] = summary


def _accept(rows, change, data, state):
    current = _summary(rows) if rows else None
    version = data['external_version']
    for row in rows:
        prior = row.get('intake')
        if prior and prior['external_version'] == version:
            if prior != data:
                raise _Refusal('Cùng external_version nhưng nội dung khác.')
            if version < current['case']['external_version'] or current.get('engine_release_id') == state['release'].release_id:
                return False
            break
    else:
        change['intake'] = data
        if current and version < current['case']['external_version']:
            change['summary'] = current
            return True
        change['received_by'] = change['actor']
    discrepancy_evidence.refresh(state, rows, change, data)
    discrepancy_fees.refresh(rows, change, data, state)
    triggers = [e['event_id'] for e in change['events']]
    if 'fee_evidence' in change:
        triggers.append(change['fee_evidence']['digest'])
    if 'intake' in change:
        triggers.insert(0, f'external_version/{version}')
    _recompute(rows, change, triggers)
    return True


def _credits(rows, incoming):
    """Only explicitly supplied obligations have a principal and an independent credit history."""
    scopes = {item['scope']: (item['principal'], [credit_trace.Entry(**x) for x in item['events']])
              for item in _summary(rows)['obligations']}
    for item in incoming:
        if not isinstance(item, dict) or set(item) != {'scope', 'principal', 'events'}:
            raise ValueError('Nghĩa vụ cần scope, principal và events.')
        scope, principal = item['scope'], item['principal']
        if not isinstance(scope, str) or not scope.strip() or type(principal) is not int or principal <= 0:
            raise ValueError('Mã nghĩa vụ hoặc số tiền gốc không hợp lệ.')
        original, events = scopes.setdefault(scope, (principal, []))
        if original != principal:
            raise ValueError('Số tiền gốc của nghĩa vụ đã thay đổi.')
        if not isinstance(item['events'], list) or not item['events']:
            raise ValueError('Thiếu sự kiện ghi có.')
        for raw in item['events']:
            if not isinstance(raw, dict) or raw.get('scope', scope) != scope:
                raise ValueError('Sai phạm vi ghi có.')
            try:
                event = credit_trace.Entry(**dict(raw, scope=scope))
            except TypeError:
                raise ValueError('Sai trường của sự kiện ghi có.') from None
            if (not all(isinstance(x, str) for x in (event.eid, event.kind, event.ref, event.at))
                    or type(event.amount) is not int or event.seq is not None and type(event.seq) is not int):
                raise ValueError('Sự kiện ghi có không hợp lệ.')
            if event not in events:
                events.append(event)
    return [dict(scope=k, principal=p, events=[asdict(e) for e in events], **credit_trace.trace(k, p, events))
            for k, (p, events) in sorted(scopes.items())]


def _document(rows, change, data):
    current = _summary(rows)
    if set(data) - {'revision'} != documents.FIELDS:
        raise ValueError('Cần doc_type, doc_key, file_name, data và issued_at.')
    key = _text(data['doc_key'], 150, 'Mã chứng từ')
    versions = [r['document'] for r in rows if 'document' in r and r['document']['doc_key'] == key]
    previous = versions[-1] if versions else None
    issued = instant(data['issued_at'])
    revision = data.get('revision')
    if 'revision' in data and (type(revision) is not int or revision < 1):
        raise ValueError('revision cần là số nguyên dương.')
    resubmission = False
    if previous:
        if previous['doc_type'] != data['doc_type']:
            raise ValueError('Không đổi loại của chứng từ đã nạp.')
        prior = previous.get('revision')
        if prior is not None:
            if revision is None:
                raise _Refusal('Cần phiên bản nguồn sau khi đã dùng revision.')
            same = next((v for v in versions if v.get('revision') == revision), None)
            if same and (same['data'] != data['data'] or instant(same['issued_at']) != issued):
                raise _Refusal('Cùng revision nhưng nội dung khác.')
            if revision <= prior:
                return False
        else:
            # Manual uploads historically permit multiple corrections at one timestamp.
            # Never replay an earlier snapshot even under a different file/request name.
            old = datetime.fromisoformat(issued) < datetime.fromisoformat(instant(previous['issued_at']))
            # A rejected manual proposal may be resubmitted after correction,
            # unless the partner explicitly cancelled a line.
            last_decision = next((r['decision'] for r in reversed(rows) if 'decision' in r), {})
            resubmission = (previous['doc_type'] == 'PARTNER_STATEMENT'
                            and previous['actor'] == change['actor']
                            and last_decision.get('decision') == 'reject'
                            and previous.get('implicit_only', False)
                            and current['version_no'] == last_decision['version_no'] + 1)
            if old or not resubmission and any(v['data'] == data['data'] and instant(v['issued_at']) == issued
                          for v in versions[:-1] if v['data'] != previous['data']):
                return False
            if revision is None and all(previous[k] == v for k, v in data.items()):
                return False
    version = len(versions) + 1
    doc = dict(data, doc_key=key, file_name=_text(data['file_name'], 250, 'Tên tệp'),
               doc_id=digest([change['case_id'], key, version]), version_no=version,
               received_at=change['at'], actor=change['actor'])
    cancelled = set()
    doc['period_ref'] = current['case'].get('period_ref', current['case']['external_case_id'])
    events, leads = documents.to_events(doc, current['case']['order_ids'], previous,
                                       period=doc['period_ref'], cancellations=cancelled)
    def line_key(e):
        return digest([e.order_id, money_key(e.cause, e.order_id, e.covers, e.reference, e.line_type, e.at)])

    def identity(e):
        return digest([line_key(e), e.amount_vnd, e.at])

    doc['cancelled'] = sorted(digest(c) for c in cancelled)
    if previous and revision is None:
        peers = [v for v in versions if instant(v['issued_at']) == issued]
        # A complete replacement also withdraws omitted rows, including bank credits.
        # Compare normalized claims, not serialized CSV order, filename or encoding.
        if not resubmission or any(e.kind != 'assert' or e.cause != 'ADJUSTMENT' for e in events):
            live = {identity(Event(**e)) for e in previous['claims']}
            removed = {identity(Event(**e)) for v in peers for e in v['claims']} - live
            if any(identity(e) in removed for e in events if e.kind in ('credit', 'assert')):
                return False
        tombstones = {k for v in peers for k in v.get('cancelled', ())}
        returning = {line_key(e) for e in events if e.kind == 'assert'} & tombstones
        if returning:
            if any(line_key(Event(**e)) in returning for v in peers for e in v['claims']):
                return False
            # The first statement was already cancelled. Keep a provisional comparison
            # for manual review, never apply it to the committed case.
            proposal = dict(change, events=[asdict(e) for e in events])
            _recompute(rows, proposal, [doc['doc_id']])
            change['proposal'] = dict(proposal['summary']['result'], provisional=True, status='CONFLICT')
            doc['ambiguous'] = sorted(returning)
            events = []
    dropped = {e.refers for e in events if e.kind == 'withdraw'}
    kept = [e for e in previous['claims'] if e['event_id'] not in dropped] if previous else []
    doc.update(implicit_only=not cancelled, claims=kept + [asdict(e) for e in events if e.kind in ('assert', 'credit')], open_leads=leads)
    change.update(document=doc, events=[asdict(e) for e in events])
    _recompute(rows, change, [e.event_id for e in events])
    return True


def _append(rows, change, data):
    _summary(rows)
    batch = data.get('events')
    if not isinstance(batch, list) or not 1 <= len(batch) <= 100:
        raise ValueError('Cần từ 1 đến 100 phản bác.')
    targets = {}
    for row in rows:
        if doc := row.get('document'):
            targets[doc['doc_key']] = targets[doc['doc_id']] = doc['doc_id']
            for claim in doc['claims']:
                targets[claim['event_id']] = claim['doc_id']
    events, notes = [], {}
    for item in batch:
        if (not isinstance(item, dict) or item.keys() - {'kind', 'refers', 'note'}
                or item.get('kind') != 'dispute' or not isinstance(item.get('refers'), str)
                or item['refers'] not in targets):
            raise ValueError('Chỉ được phản bác chứng từ đã nạp.')
        ref = item['refers']
        note = _text(item['note'], 1000, 'Lý do') if 'note' in item else ''
        eid = digest(['dispute', change['actor'], targets[ref], ref, note, change['at']])
        if eid not in notes:
            events.append(Event(eid, 'dispute', '', 0, 'NOTE', change['at'], change['at'],
                                refers=ref, doc_id=targets[ref]))
            notes[eid] = note
    change.update(events=[asdict(e) for e in events], notes=notes)
    _recompute(rows, change, list(notes))
    return True


def _independent(rows, actor):
    if any(actor in r['summary'].get('contributors', ()) for r in rows):
        raise IndependentReviewerRequired('Người cung cấp chứng từ không thể duyệt.')
    if any(r['actor'] == actor and ('intake' in r or 'document' in r or 'events' in r or 'fee_evidence' in r) for r in rows):
        raise IndependentReviewerRequired('Người đã nhập hồ sơ hoặc góp chứng từ không thể xử lý hay duyệt hồ sơ này.')


def _resolve(rows, change, data):
    _summary(rows)
    _independent(rows, change['actor'])
    target = data.get('event_digest')
    original = next((e for e in _remaining_events(rows) if digest(e) == target), None)
    if original and original['kind'] == 'withdraw' and (original.get('doc_id') or original.get('evidence_ids')):
        raise ValueError('Không thể xóa tin rút có chứng từ. Cần bản mới từ nguồn.')
    if original is None:
        raise ValueError('Không tìm thấy sự kiện hoặc đã xử lý trước đó.')
    change['resolution'] = dict(event_digest=target, note=_text(data.get('note'), 500, 'Lý do'),
                                actor=change['actor'], at=change['at'])
    _recompute(rows, change, [target])
    return True


def _decide(rows, change, data):
    current = _summary(rows)
    number, action, actor = data.get('version_no'), data.get('decision'), change['actor']
    if type(number) is not int or action not in ('approve', 'reject'):
        raise ValueError('Cần version_no và quyết định approve hoặc reject.')
    if number != current['version_no'] or current['status'] in ('APPROVED', 'REJECTED'):
        raise _Refusal('Phiên bản đã thay đổi hoặc đã có quyết định.')
    _independent(rows, actor)
    if action == 'approve' and (current.get('missing') or current.get('route', 'investigate') != 'investigate'):
        raise _Refusal('Cần kiểm tra thay đổi hoặc bổ sung nguồn trước khi duyệt.')
    if action == 'approve' and current.get('publication',{}).get('reason') in ('possible_duplicate','order_conflict'):
        raise _Refusal('Cần xác minh liên kết giao dịch tại nguồn.')
    if action == 'approve':
        # Older deployments accepted hand-entered claims, including self-declared ENGINE.
        active = set(current['result']['active'])
        if any(e['event_id'] in active and not e.get('doc_id') and not e.get('evidence_ids')
               for e in _remaining_events(rows)):
            raise ValueError('Cần loại khoản khai tay và nạp chứng từ gốc trước khi duyệt.')
    if action == 'approve' and current['result']['status'] != 'EXPLAINED':
        raise ValueError('Chưa giải thích đủ hoặc còn chứng từ cần xác minh.')
    change['decision'] = dict(decision=action, version_no=number, note=_text(data.get('note'), 500, 'Ghi chú'),
                              external_version=current['case']['external_version'], actor=actor, at=change['at'])
    change['summary'] = dict(current, status='APPROVED' if action == 'approve' else 'REJECTED')
    return True


def _write(store, state, principal, body, operation, case_id=None):
    mid, release = state['ctx'].merchant_id, state['release']
    reviewing = operation in (_decide, _resolve)
    role = require(principal, mid, 'approve_1' if reviewing else 'propose')
    if not principal.explicit or release.merchant_id != mid:
        raise PermissionError('Cần tài khoản có tên đúng cửa hàng.')
    data = {k: v for k, v in body.items() if k not in META}
    csv = operation is _accept and 'csv' in data
    if operation is _accept:
        if csv and len(data) > 1:
            raise ValueError('Không gửi csv kèm trường hồ sơ khác.')
        items = intake.read_csv(data['csv']) if csv else [intake.read(data)]
        allowed = intake.REQUIRED | intake.LISTS | {'csv'}
        case_id = _case_id(mid, items[0])
    else:
        items = [data]
        allowed = {_append: {'events'}, discrepancy_work.assign: discrepancy_work.FIELDS, discrepancy_fees.attach: discrepancy_fees.FIELDS,
                   _document: documents.FIELDS | {'revision'}, _resolve: {'event_digest', 'note'},
                   _decide: {'decision', 'version_no', 'note'}}[operation]
        if data.keys() - allowed:
            raise ValueError('Trường không hỗ trợ ' + ', '.join(sorted(data.keys() - allowed)))
    mark = digest(['discrepancy', operation.__name__, case_id, items, principal.account_id, csv])
    try:
        request, version = _guard(body, allowed, release)
        with store.transaction(mid):
            links = state.get('erp_links', {})
            if operation is _accept and links:
                linked = [links.get((i['source_system'], i['external_case_id'])) for i in items]
                if any(linked):
                    if csv or len(items)!=1:
                        raise _Refusal('Gửi riêng từng liên kết ERP đã xác minh.')
                    # The alias attests identity only. The server release owns the money and revision.
                    store.require_active_release(mid,release.release_id)
                    cid = 'DX-' + digest(linked[0])
                    if not _changes(store,mid,cid):
                        raise _Refusal('Đang chờ hồ sơ từ bản công bố.')
                    existing = case_file(store,state,cid,principal)
                    canonical = dict(existing['case'],source_system=items[0]['source_system'],
                                     external_case_id=items[0]['external_case_id'])
                    canonical.pop('period_ref',None)
                    if canonical!=items[0] or existing.get('engine_release_id')!=release.release_id:
                        raise _Refusal('Căn cứ ERP khác bản công bố hiện hành.')
                    return dict(existing,existing=True)
            histories = {}
            for cid in ({_case_id(mid, item) for item in items} if csv else [case_id]):
                histories[cid] = prior = _changes(store, mid, cid)
                if prior and not discrepancy_work.visible(_summary(prior), principal, mid):
                    raise PermissionError('Ngoài nhóm được giao.')
                if prior and _summary(prior).get('publication'):
                    delivery = store.get(ZONE,'settlement_delivery',mid,'current')
                    if delivery and delivery['pending']:
                        raise _Refusal('Đang chờ chuyển bản đối soát mới.')
                if prior and _summary(prior)['result'] is None:
                    raise _Refusal('Cần bản đối soát đủ căn cứ trước khi cập nhật hồ sơ.')
            if saved := _repeat(store, mid, request, mark):
                if operation is _accept:
                    if csv:
                        saved['cases'] = [dict(c, existing=True) for c in saved['cases']]
                    else:
                        saved['existing'] = True
                return saved
            store.require_active_release(mid, release.release_id)
            writes, responses = [], []
            for item in items:
                if operation is _accept:
                    case_id = _case_id(mid, item)
                rows = histories[case_id]
                team = _summary(rows).get('assignment') if rows else None
                if team and reviewing and principal.account_id != team['reviewer']:
                    raise PermissionError('Sai người duyệt.')
                if team and operation is discrepancy_work.assign and role != 'owner' and principal.account_id != team['recipient']:
                    raise PermissionError('Sai người bàn giao.')
                change = dict(case_id=case_id, actor=principal.account_id, at=_now())
                if operation is _accept:
                    added = _accept(rows, change, item, state)
                elif operation is discrepancy_work.assign:
                    _summary(rows)
                    added = operation(rows, change, item, state, _independent)
                elif operation is discrepancy_fees.attach:
                    _summary(rows)
                    added = operation(rows, change, item, state)
                    if added:
                        _recompute(rows, change, [change['fee_evidence']['digest']])
                else:
                    if operation is _decide and _summary(rows).get('engine_release_id') not in (None, release.release_id):
                        raise _Refusal('Đã có bản đối soát mới, cần nhận lại hồ sơ trước khi duyệt.')
                    added = operation(rows, change, item)
                if not added and operation is _document:
                    store.audit(mid, principal.account_id, 'discrepancy_ignored', case_id,
                                dict(request_id=request, input_digest=mark, revision=item.get('revision'),
                                     doc_key=item['doc_key'], issued_at=item['issued_at']))
                if added:
                    rows.append(change)
                    writes.append((CHANGE, f'{case_id}/{len(rows):012d}', change, 0))
                current = _summary(rows)
                reply = dict(current, work=discrepancy_work.work(current, _now()), existing=not added)
                if 'proposal' in change:
                    # The manual upload endpoint historically previews the submitted balance.
                    # Neither this preview nor the proposed events enter the case ledger.
                    reply.update(result=change['proposal'], proposed_result=change['proposal'],
                                 current_result=current['result'], provisional=True)
                responses.append(reply)
            response = dict(cases=responses) if csv else responses[0]
            if not writes:
                return dict(response, version=_version(store, mid))
            if version != _version(store, mid):
                raise _Refusal('Dữ liệu đã thay đổi, hãy tải lại hồ sơ.')
            kind, key, payload, _ = writes[0]
            return _commit(store, mid, principal, release, request, version, mark, kind, key,
                           payload, response, also=writes[1:])
    except VersionConflict as exc:
        # The original transaction is already rolled back. A refusal must survive independently.
        reason = str(exc) if isinstance(exc, _Refusal) else 'Phiên bản hoặc mã yêu cầu không còn phù hợp.'
        with store.transaction(mid):
            store.audit(mid, principal.account_id, REFUSED, case_id,
                        dict(request_id=body.get('request_id'), input_digest=mark, reason=reason))
        raise VersionConflict(reason) from exc


def receive(store, state, principal, body) -> dict:
    return _write(store, state, principal, body, _accept)


def assign(store, state, principal, case_id, body) -> dict:
    return _write(store, state, principal, body, discrepancy_work.assign, case_id)


def add_fee_evidence(store, state, principal, case_id, body) -> dict:
    return _write(store, state, principal, body, discrepancy_fees.attach, case_id)


def add_document(store, state, principal, case_id, body) -> dict:
    return _write(store, state, principal, body, _document, case_id)


def add_events(store, state, principal, case_id, body) -> dict:
    return _write(store, state, principal, body, _append, case_id)


def resolve(store, state, principal, case_id, body) -> dict:
    return _write(store, state, principal, body, _resolve, case_id)


def decide(store, state, principal, case_id, body) -> dict:
    return _write(store, state, principal, body, _decide, case_id)


def dossier(store, state, case_id: str, principal=None) -> dict:
    file = case_file(store, state, case_id, principal)
    if file['result'] is None:
        raise ValueError('Chưa đủ căn cứ để xuất hồ sơ tiền.')
    return dict(discrepancy_next.handoff(file), work=file['work'], fee_check=file['fee_check'],
                merchant_id=file['merchant_id'], release_id=file['release_id'], version=file['version'])
