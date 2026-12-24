"""Tie a plan to the named review of its finding (R13). Notes are never ledger input."""
from datetime import datetime

from backend.shared_state.errors import VersionConflict

from .audit import AuditedRefusal


STALE = 'Ý kiến đối chiếu đã thay đổi. Kiểm tra chứng từ và lập lại đề xuất trước khi ký hoặc bàn giao.'

HOLDS = ('disputed', 'reported_remittance')
_REFUSALS = {
    'missing': 'Kế toán cần xác nhận nguyên nhân trước khi ký hoặc bàn giao đề nghị này.',
    'stale': 'Căn cứ của hồ sơ đã thay đổi. Kế toán cần xác nhận lại nguyên nhân trước khi ký hoặc bàn giao.',
    'held': 'Kế toán chưa đồng ý với nguyên nhân. Chỉ được xin chứng từ 0 đồng hoặc hẹn kiểm lại.',
}


class ConfirmationRequired(AuditedRefusal):
    """No accountant currently stands behind the finding this plan acts on."""
    action = 'finding_confirmation_required'


def needs_confirmation(plan):
    """Money, books and refunds need it. A 0 VND evidence request or a recheck does not."""
    if plan['action_kind'] in ('wait_and_recheck', 'no_action'):
        return False
    return bool(plan['action_kind'] != 'request_data' or plan['recoverable_vnd'])


def finding_review(row, basis, refused_at=None):
    """Compare the latest human review with the facts now on the case, not with a release number.

    A partner refusal is a new fact as well: a review given before ``refused_at`` no longer stands.
    """
    if not row:
        return dict(state='missing')
    data = row['payload']
    if review_state(row).get('status') in HOLDS:
        state = 'held'
    elif data['disposition'] != 'confirmed' or data.get('role') != 'accountant':
        state = 'missing'
    else:
        answered = not refused_at or datetime.fromisoformat(data['at']) > datetime.fromisoformat(refused_at)
        state = 'confirmed' if basis and data.get('finding_basis') == basis and answered else 'stale'
    return dict(state=state, disposition=data['disposition'], actor=data['actor'],
                actor_name=data.get('actor_name') or data['actor'], at=data['at'])


def unbound(plan):
    """Drafted before findings had to be confirmed: no review can match it, so it must be drafted again."""
    return needs_confirmation(plan) and not plan.get('finding_basis')


def confirmation(store, mid, plan):
    if not needs_confirmation(plan):
        return dict(state='not_required')
    return finding_review(store.get_entry('Z4b', 'HumanDisposition', mid, plan['case_key']), plan.get('finding_basis'),
                          refused_at(store, mid, plan['case_key']))


def refused_at(store, mid, key):
    return (store.get('Z6', 'CaseLifecycle', mid, key) or {}).get('refused_at')


def require_confirmed(store, mid, plan, stage):
    """Call inside the transaction that signs or hands off, so a concurrent review cannot slip past."""
    state = confirmation(store, mid, plan)['state']
    if state in _REFUSALS:
        raise ConfirmationRequired(_REFUSALS[state], dict(stage=stage, state=state, release_id=plan.get('release_id'),
                                                          proposal_version=plan['version']))


def human_review(store, mid, key):
    # A new cut does not by itself resolve an open contradiction. An explicit
    # review can lift the hold but cannot change a shipment, payment or balance.
    return review_state(store.get_entry('Z4b', 'HumanDisposition', mid, key))


def review_state(row):
    if not row:
        return {}
    data = row['payload']
    state = data.get('evidence_status')
    if not state and data['disposition'] in ('corrected', 'rejected'):
        state = 'disputed'
    # A lifted hold keeps its version when the same facts are confirmed again later.
    if not state:
        return {}
    signal = dict(version=data.get('evidence_version') or row['version'], status=state)
    if state == 'disputed' and data.get('corrected_code'):
        signal['corrected_code'] = data['corrected_code']
    return signal


def stale(store, mid, payload):
    key = payload.get('case_key')
    if not key:
        return False
    if (payload.get('action_code') == 'claim_cod' and 'policy_binding' in payload
            and 'human_review' not in payload):
        return True  # Recheck pre-gate COD proposals against the shipment before signing.
    return human_review(store, mid, key) != payload.get('human_review', {})


def require_current(store, mid, payload):
    if stale(store, mid, payload):
        raise VersionConflict(STALE)
