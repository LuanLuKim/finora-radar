"""Bind Z6 to exact active Z5 proposals and track open action scope."""
from backend.contracts import CaseRef, ResolutionProposal
from backend.governance import decision_review, evidence
from backend.shared_state.zones import ActiveGuard, ZoneStore

from .lifecycle import advance, open_case, repair_transition_audit

PROPOSAL_KIND = 'proposal'


def proposal_guard(key: str, version: int) -> ActiveGuard:
    return dict(zone='Z5', kind=PROPOSAL_KIND, key=key, version=version)


def bind_proposal(store: ZoneStore, ref: CaseRef, order_ids: list[str], payload: dict, actor: str) -> dict:
    proposal = ResolutionProposal.from_dict(payload)
    current = open_case(store, ref, order_ids, lineage=payload.get('lineage'))
    guard = proposal_guard(ref.case_key, proposal.version)
    if current['payload']['proposal_version'] != proposal.version:
        current = advance(store, current, 'proposed', actor, guard=guard, changes=dict(
            case_ref=ref.to_dict(), order_ids=order_ids, proposal_version=proposal.version, release_id=ref.release_id,
            plan_bindings=[dict(proposal_id=proposal.proposal_id, version=proposal.version, release_id=ref.release_id)],
            deadline=payload['deadline'], deadline_risk=payload['deadline_risk'], recheck_on=proposal.recheck_on,
            outcome=None, outcome_attribution=None))
    else:
        repair_transition_audit(store, current)
    if current['payload']['status'] == 'proposed':
        confirmed = evidence.confirmation(store, ref.merchant_id, payload)['state'] in ('confirmed', 'not_required')
        target = {'wait_and_recheck': 'watching', 'no_action': 'no_action'}.get(
            proposal.action_kind, 'awaiting_approval' if confirmed else 'awaiting_confirmation')
        if target == 'no_action' and decision_review.blocks(payload):
            target = 'reopened'
        current = advance(store, current, target, actor, guard=guard)
    return current
