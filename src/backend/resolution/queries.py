"""Read-only C06 projections for proposal eligibility."""
from backend.contracts import CaseRef
from backend.shared_state.zones import ZoneStore

from .lifecycle import CASE_KIND, InvalidTransition

MONITORING = frozenset({'sent_simulated', 'handed_off', 'awaiting_response'})
OPEN_ACTION = MONITORING | {'proposed', 'awaiting_confirmation', 'awaiting_approval', 'approved'}
ANY_FAMILY = '*'
REFUND = 'refund'  # One unanswered refund blocks every refund of its case, whatever finding asks for it.


def sent_plan(store: ZoneStore, merchant_id: str, case_key: str, identity: str) -> tuple[dict | None, dict | None]:
    """A handoff record and the proposal version it carried."""
    record = store.get('Z6', 'HandoffRecord', merchant_id, identity)
    return record, record and store.get('Z5', 'proposal', merchant_id, case_key, record['proposal_version'])


def blocked_scopes(store: ZoneStore, merchant_id: str, replacing_case_key: str) -> set[tuple[str, str]]:
    """Family and subject of every open action. An obligation in a live action is closed to all families (R13.2)."""
    blocked = set()
    for entry in store.list('Z6', CASE_KIND, merchant_id):
        case, key = entry['payload'], entry['key']
        for identity in case.get('live_handoffs', ()):  # Sent before the case reopened, and still unanswered.
            _, sent = sent_plan(store, merchant_id, key, identity)
            blocked.update((ANY_FAMILY, oid) for oid in sent['obligation_ids'])
            if sent['action_kind'] == REFUND:
                blocked.add((REFUND, key))
        if key == replacing_case_key and case['status'] not in MONITORING and not case['handoff_id']:
            continue
        if case['status'] not in OPEN_ACTION and not case['handoff_id']:
            continue
        version = case['proposal_version']
        if case['handoff_id']:
            handoff = store.get('Z6', 'HandoffRecord', merchant_id, case['handoff_id'])
            version = handoff['proposal_version'] if handoff else version
        proposal = store.get('Z5', 'proposal', merchant_id, key, version) if version else None
        if proposal and proposal['action_kind'] not in {'no_action', 'wait_and_recheck'}:
            blocked.update((proposal['family'], subject) for subject in proposal['scope_subjects'])
            if case['status'] in OPEN_ACTION:
                blocked.update((ANY_FAMILY, oid) for oid in proposal.get('obligation_ids', ()))
    return blocked


def ensure_can_propose(store: ZoneStore, ref: CaseRef) -> None:
    active = store.get('Z6', CASE_KIND, ref.merchant_id, ref.case_key)
    if active and active['status'] in MONITORING | {'resolved'}:
        raise InvalidTransition(f"cannot replace a {active['status']} case without a recheck")


