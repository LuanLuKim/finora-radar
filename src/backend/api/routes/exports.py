"""Version-pinned, read-only accountant exports through the existing JSON proxy."""
from backend.governance import agreements
from backend.governance.authz import require
from backend.governance.decision_review import for_display
from backend.presentation.accountant import dossier
from backend.presentation.dossier_export import partner_sections, sections
from backend.presentation.export_files import render_export
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock

from . import HttpError


def _partner_snapshot(store, ctx, release, data, resolve_approver):
    case, plan = data['case'], data.get('proposal') or {}
    key, mid = case['case_key'], release.merchant_id
    if data['status'] not in ('approved', 'handed_off', 'sent_simulated', 'awaiting_response'):
        raise VersionConflict('Cần phê duyệt bản hiện tại trước khi xuất cho đối tác.')
    stored = store.get('Z5', 'proposal', mid, key, plan.get('version')) if plan else None
    if (not stored or stored['release_id'] != release.release_id or case.get('evidence_hold')
            or plan.get('policy_stale') or agreements.stale(store, mid, stored)
            or (for_display(stored, store=store, merchant_id=mid) or {}).get('blocking')):
        raise VersionConflict('Cần kiểm tra lại hồ sơ trước khi xuất.')
    signatures = [a for a in data['approvals'] if a['proposal_version'] == stored['version']
                  and a['proposal_id'] == stored['proposal_id'] and a['decision'] == 'approve']
    if not signatures or len({a['actor'] for a in signatures}) != data['approvers_required']:
        raise VersionConflict('Chưa đủ người duyệt.')
    for row in signatures:
        signer = resolve_approver(row['actor'])
        if signer.account_id != row['actor'] or require(signer, mid, f"approve_{row['step']}") != row['role']:
            raise PermissionError('Quyền ký đã thay đổi.')

    return partner_sections(ctx, release, data, stored)


def routes(api):
    def export(match, query, body, principal):
        mid, key = match
        require(principal, mid, 'investigate')
        if not principal.explicit:
            raise PermissionError('named principal required')
        fields = {'format', 'release_id', 'version', 'status', 'signatures'}
        if set(query) != fields or any(len(v) != 1 for v in query.values()):
            raise HttpError(400, 'missing case binding')
        kind = query['format'][0]
        if kind not in ('print', 'xlsx', 'zip', 'partner'):
            raise HttpError(400, 'unknown export format')
        ctx, release = api.binding(mid)
        store = api.workflow.store
        with merchant_lock(mid):
            store.require_active_release(mid, release.release_id)
            try:
                data = dossier(store, ctx, release, key, principal)
            except KeyError as exc:
                raise HttpError(404, 'case not found') from exc
            if (query['release_id'] != [release.release_id] or query['status'] != [data['status']]
                    or query['version'] != [str((data['proposal'] or {}).get('version', 0))]
                    or query['signatures'] != [str(len(data['approvals']))]):
                raise VersionConflict('reload the case before exporting')
            snapshot = (_partner_snapshot(store, ctx, release, data, api.principal)
                        if kind == 'partner' else sections(store, ctx, release, data))
        return render_export(key, snapshot, kind)

    return [('GET', r'/api/merchants/([^/]+)/cases/([^/]+)/export', export)]
