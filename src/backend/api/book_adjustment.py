"""Apply a fully approved fee adjustment only to a new Finora demo snapshot."""
from __future__ import annotations

import base64
import csv
import io
from collections import defaultdict

from backend.common.canonical import canonical_json, sha256_hex
from backend.governance import agreements, approval, decision_review, evidence
from backend.governance.authz import require
from backend.resolution.lifecycle import CASE_KIND
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock

from .source_import import publish_files

_FEE = ('payment_fee', 'fee_booked_vnd', 'Phí thanh toán')
_FIELDS = {
    'FEE_NOT_ACCRUED': _FEE,
    'STALE_FEE_SCHEDULE': _FEE,
    'COMMISSION_NOT_ACCRUED': ('commission', 'commission_booked_vnd', 'Hoa hồng sàn'),
    'WITHHOLDING_NOT_ACCRUED': ('withholding', 'withholding_booked_vnd', 'Khoản khấu trừ'),
}
_UNSUPPORTED = 'Chưa đủ chứng từ để điều chỉnh toàn bộ đề xuất. Kiểm tra sổ và bảng kê thanh toán.'


def _rows(ctx, release, plan, ref):
    """Accept a complete, single-component group. Never infer a fee from a gross balance."""
    mid = release.merchant_id
    if (not ref or ref['case_key'] != plan['case_key'] or ref['merchant_id'] != mid
            or ref['release_id'] != release.release_id or ref['money_state'] != 'books_only'
            or ref['cause_status'] != 'verified' or ref['customer_money'] or ref['primary_code'] not in _FIELDS
            or sorted(ref['obligation_ids']) != sorted(plan['obligation_ids'])):
        return []
    component, field, label = _FIELDS[ref['primary_code']]
    findings = {f.finding_key: f for f in release.findings if f.finding_key in ref['finding_keys']}
    obligations = [o for o in release.obligations if o.obligation_id in plan['obligation_ids']]
    if (not obligations or len(obligations) != len(ref['finding_keys'])
            or {k for o in obligations for k in o.finding_keys} != set(ref['finding_keys'])):
        return []
    orders = {o.order_id: o for o in release.orders}
    sales = {r.key: r.get('channel_order_ref') for r in ctx.snapshot.records('sales_orders') if r.merchant_id == mid}
    captures = defaultdict(list)
    for payment in ctx.snapshot.records('payments'):
        if payment.merchant_id == mid and payment.get('status') == 'success' and payment.get('provider_txn_id'):
            captures[payment.get('provider_code'), payment.get('provider_txn_id')].append(payment.get('order_id'))
    books = {r.key: r for r in ctx.snapshot.records('ar_subledger') if r.merchant_id == mid}
    lines = {'settlement_lines:' + r.key: r for r in ctx.snapshot.records('settlement_lines')
             if r.merchant_id == mid}
    rows = {}
    for obligation in obligations:
        if (obligation.kind != 'correct_books' or obligation.status != 'open' or obligation.customer_money
                or not obligation.involves_books or len(obligation.finding_keys) != 1):
            return []
        finding = findings.get(obligation.finding_keys[0])
        if (not finding or finding.scope_type != 'order' or finding.merchant_id != mid
                or finding.verification_status != 'record_backed' or finding.code != ref['primary_code']
                or obligation.obligation_id not in finding.obligation_ids):
            return []
        oid = finding.scope_id
        state, ar = orders.get(oid), books.get(f'{mid}|{oid}')
        if (oid in rows or not state or state.money_state != 'received' or state.books_state != 'mismatch'
                or not ar or ar.get('order_id') != oid or 'ar_subledger:' + ar.key not in finding.evidence):
            return []
        refs = [k for k in finding.evidence if k.startswith('settlement_lines:')]
        if any(k not in lines for k in refs):
            return []
        matches = [k for k in refs if lines[k].get('line_type') == component]
        if len(matches) != 1:
            return []
        line = lines[matches[0]]
        if (not sales.get(oid) or line.get('channel_order_ref') != sales[oid]
                or captures[line.get('provider_code'), line.get('provider_txn_id')] != [oid]):
            return []
        before, debit = ar.get(field), line.get('amount_vnd')
        if type(before) is not int or before < 0 or type(debit) is not int or debit >= 0:
            return []
        delta = -debit - before
        if delta <= 0 or delta != obligation.amount_vnd or delta != ar.get('open_ar_vnd'):
            return []
        rows[oid] = dict(order_id=oid, field=field, label=label, before_vnd=before, after_vnd=-debit,
                         difference_vnd=delta, open_ar_before_vnd=delta, open_ar_after_vnd=0,
                         source_refs=['ar_subledger:' + ar.key, *matches])
    return [rows[k] for k in sorted(rows)]


def _signers(api, mid, key, principal, plan, state):
    store = api.workflow.store
    agreements.require_current(store, mid, plan)
    evidence.require_confirmed(store, mid, plan, 'book_adjustment')
    if decision_review.mode() != 'enforce' or decision_review.blocks(plan):
        raise decision_review.ReviewBlocked('Cần đề xuất đã qua Recovery Quality Gate trước khi điều chỉnh.')
    records = approval.list_approvals(store, mid, principal, key, plan['version'])
    if (state['status'] != 'approved' or state['handoff_id'] or len(records) != 2
            or records[0].actor == records[1].actor or records[0].role != 'accountant'):
        raise VersionConflict('Cần hai người khác nhau duyệt cùng phiên bản trước khi điều chỉnh.')
    for step, record in enumerate(records, 1):
        if (record.step != step or record.decision != 'approve' or record.proposal_id != plan['proposal_id']
                or record.proposal_version != plan['version']):
            raise VersionConflict('Chữ ký không khớp đề xuất hiện tại.')
        if require(api.principal(record.actor), mid, f'approve_{step}') != record.role:
            raise PermissionError('signer assignment changed')
    if principal.account_id != records[0].actor:
        raise PermissionError('first accountant only')
    return [r.actor for r in records]


def _bundle(ctx, result, plan):
    # Only these columns exist in the internally generated correction. All others are copied unchanged.
    columns = ('merchant_id', 'order_id', result['field'], 'open_ar_vnd', 'updated_at')
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for row in result['rows']:
        writer.writerow((ctx.merchant_id, row['order_id'], row['after_vnd'], row['open_ar_after_vnd'],
                         ctx.as_of.isoformat()))
    file = dict(source='ar_subledger', correction=True, mapping={k: i for i, k in enumerate(columns)},
                data=base64.b64encode(buffer.getvalue().encode()).decode(),
                proposal_id=plan['proposal_id'], proposal_version=plan['version'], base_release_id=plan['release_id'])
    return dict(files=[file], cutoff=ctx.as_of_date.isoformat(), release_id=plan['release_id'])


def _check_preview(preview, rows):
    changes = preview['changes']
    if (not preview['can_apply'] or preview['errors'] or len(changes) != len(rows)
            or {c['order_id'] for c in changes} != {r['order_id'] for r in rows}):
        raise VersionConflict(_UNSUPPORTED)
    for change in changes:
        before, after = change['before'], change['after']
        if (not before or not after or after['books_state'] != 'consistent'
                or any(before[k] != after[k] for k in before if k not in ('primary_code', 'books_state'))):
            raise VersionConflict(_UNSUPPORTED)


def _retry(api, mid, key, actor, request):
    # Authorization is recorded before publishing. Only a committed source receipt proves application,
    # including after a crash between the DB commit and delivery of the HTTP response.
    for item in reversed(api.workflow.store.audit_trail(mid, key)):
        if item['action'] != 'book_adjustment_authorized':
            continue
        detail = item['detail']
        if detail['request'] != request:
            continue
        receipt = api.db.get_artifact(mid, 'Z1', 'source_bundle', detail['sha256'])
        if not receipt:
            continue
        saved = receipt['payload']
        if (saved['base_release_id'] != request['release_id'] or saved['actor'] != item['actor']
                or sha256_hex(saved['preview_id']) != detail['preview_digest']):
            continue
        if actor != item['actor']:
            raise PermissionError('first accountant only')
        return dict(detail['preview'], applied=False, duplicate=True, release_id=saved['release_id'],
                    base_release_id=request['release_id'], receipt_id=saved['receipt_id'])
    return None


def adjust(api, mid, key, principal, *, request=None):
    if not api.demo or not principal or not principal.explicit:
        raise PermissionError('demo only')
    with api._lock, merchant_lock(mid):
        actor = principal.account_id
        principal = api.principal(actor)
        role = require(principal, mid, 'handoff' if request else 'investigate')
        if request:
            if role != 'accountant':
                raise PermissionError('accountant only')
            if retry := _retry(api, mid, key, actor, request):
                return retry
        store = api.workflow.store
        ctx, release = api.binding(mid)
        store.require_active_release(mid, release.release_id)
        entry = store.get_entry('Z5', 'proposal', mid, key)
        state = store.get('Z6', CASE_KIND, mid, key)
        plan = entry and entry['payload']
        version = entry and entry['version']
        result = dict(available=False, can_apply=False, version=version, release_id=release.release_id,
                      before_vnd=None, after_vnd=None, difference_vnd=None, field=None, label=None,
                      source_refs=[], rows=[], reason=_UNSUPPORTED)
        if (not plan or not state or not release.may_activate or plan['case_key'] != key
                or state['release_id'] != release.release_id or plan['release_id'] != release.release_id
                or state['proposal_version'] != version or plan['version'] != version
                or plan['action_kind'] != 'book_correction' or plan.get('action_code') != 'correct_books'
                or not plan['involves_books'] or not plan.get('obligation_ids')
                or request and request != dict(version=version, release_id=release.release_id)):
            if request:
                raise VersionConflict('inactive book correction')
            return result
        approval.check_obligations(mid, plan, release)
        rows = _rows(ctx, release, plan, state.get('case_ref'))
        if not rows or sum(r['difference_vnd'] for r in rows) != plan['recoverable_vnd']:
            if request:
                raise VersionConflict(_UNSUPPORTED)
            return result
        result.update(available=True, rows=rows, label=rows[0]['label'], field=rows[0]['field'], reason='',
                      source_refs=[ref for row in rows for ref in row['source_refs']],
                      **{k: sum(r[k] for r in rows) for k in ('before_vnd', 'after_vnd', 'difference_vnd')})
        try:
            signers = _signers(api, mid, key, principal, plan, state)
        except (VersionConflict, PermissionError) as exc:
            if request:
                raise
            result['reason'] = ('Chỉ kế toán đã ký bước một và còn đủ quyền được áp dụng.'
                                if isinstance(exc, PermissionError) else str(exc))
            return result
        if not request:
            return dict(result, can_apply=True)
        body = _bundle(ctx, result, plan)
        preview = publish_files(api, mid, principal, body, False)
        _check_preview(preview, rows)
        sha = sha256_hex(canonical_json(dict(merchant_id=mid, files=body['files'], cutoff=ctx.as_of_date)))
        store.audit(mid, actor, 'book_adjustment_authorized', key, dict(
            request=request, proposal_id=plan['proposal_id'], signers=signers, preview=result,
            decision_fingerprint=plan['decision_review']['fingerprint'], sha256=sha,
            preview_digest=sha256_hex(preview['preview_id'])))
        applied = publish_files(api, mid, principal, dict(body, preview_id=preview['preview_id'], confirm=True), True)
        if not applied['applied']:
            raise VersionConflict('publication was not applied')
        return dict(result, applied=True, duplicate=False, release_id=applied['release_id'],
                    base_release_id=release.release_id, receipt_id=f'IMP-{mid}-{sha}',
                    projection_pending=applied['projection_pending'])
