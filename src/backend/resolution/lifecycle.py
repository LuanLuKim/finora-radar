"""Deterministic C06 state transitions and audited commits."""
from __future__ import annotations

from typing import Literal, TypedDict

from backend.contracts import CaseLifecycle, CaseRef
from backend.governance.lineage import proposal_links, signers
from backend.shared_state.zones import ActiveGuard, ZoneStore

Status = Literal['open', 'proposed', 'awaiting_confirmation', 'awaiting_approval', 'approved', 'sent_simulated',
                 'handed_off', 'awaiting_response', 'resolved', 'reopened', 'rejected', 'watching', 'no_action']

CASE_KIND = 'CaseLifecycle'
HANDOFF_KIND = 'HandoffRecord'
_TRANSITIONS = {
    'open': {'proposed', 'resolved'},
    'proposed': {'awaiting_confirmation', 'awaiting_approval', 'watching', 'no_action', 'resolved', 'reopened'},
    'awaiting_confirmation': {'awaiting_approval', 'proposed', 'resolved', 'reopened'},
    'awaiting_approval': {'approved', 'rejected', 'proposed', 'resolved', 'reopened'},
    'approved': {'sent_simulated', 'handed_off', 'awaiting_approval', 'proposed', 'resolved', 'reopened'},
    'sent_simulated': {'awaiting_response', 'resolved', 'reopened'},
    'handed_off': {'awaiting_response', 'resolved', 'reopened'},
    'awaiting_response': {'resolved', 'reopened'},
    'resolved': {'reopened'},
    'reopened': {'proposed', 'resolved'},
    'rejected': {'proposed', 'resolved', 'reopened'},
    'watching': {'reopened', 'proposed', 'resolved'},
    'no_action': {'reopened', 'proposed', 'resolved'},
}


class InvalidTransition(ValueError):
    """The requested workflow change is not allowed."""


class CasePayload(TypedDict):
    case_ref: dict
    status: Status
    outcome_attribution: str | None
    proposal_version: int | None
    plan_bindings: list[dict]
    release_id: str
    order_ids: list[str]
    deadline: str | None
    deadline_risk: bool
    recheck_on: str | None
    handoff_id: str | None
    outcome: dict | None



def transition(current: Status, target: Status) -> Status:
    if target not in _TRANSITIONS[current]:
        raise InvalidTransition(f'cannot transition from {current} to {target}')
    return target


def open_case(store: ZoneStore, case_ref: CaseRef, order_ids: list[str], *, deadline: str | None = None,
              deadline_risk: bool = False, lineage: dict | None = None) -> dict:
    mid, key = case_ref.merchant_id, case_ref.case_key
    entry = store.get_entry('Z6', CASE_KIND, mid, key)
    if entry is not None:
        return entry
    payload: CasePayload = dict(case_ref=case_ref.to_dict(), **CaseLifecycle('open').to_dict(),
                                proposal_version=None, plan_bindings=[], release_id=case_ref.release_id, order_ids=order_ids,
                                deadline=deadline, deadline_risk=deadline_risk, recheck_on=None, handoff_id=None,
                                outcome=None)
    details = dict(lineage or {}, status='open', release_id=case_ref.release_id, approver_names=[])
    with store.transaction(mid):
        store.put('Z6', CASE_KIND, mid, key, dict(payload), 'resolution', expected_version=0)
        store.audit(mid, 'resolution', 'case_opened', key, details)
    return store.get_entry('Z6', CASE_KIND, mid, key)


def advance(store: ZoneStore, entry: dict, target: Status, actor: str, *, guard: ActiveGuard | None = None,
            changes: dict | None = None) -> dict:
    mid, key = entry['merchant_id'], entry['key']
    current = entry['payload']['status']
    payload = {**entry['payload'], **(changes or {}), 'status': transition(current, target)}
    details = {'from': current, 'to': target, 'proposal_version': payload['proposal_version'],
               'release_id': payload['release_id'], 'transition_version': entry['version'] + 1}
    if target == 'resolved' and (outcome := payload.get('outcome')) and outcome.get('receipt_id'):
        details.update(outcome_release_id=outcome['release_id'], base_release_id=outcome['base_release_id'],
                       receipt_id=outcome['receipt_id'], confirmed_by=outcome['confirmed_by'],
                       outcome_evidence_refs=outcome['evidence_refs'])
    if version := payload['proposal_version']:
        binding = proposal_links(store, mid, key, version)
        if binding:
            records = signers(store, mid, key, version, binding['proposal_id'])
            details.update(binding, approver_names=[r['name'] for r in records if r['decision'] == 'approve'])
    payload['transition_receipt'] = {'actor': actor, 'detail': details}
    with store.transaction(mid):
        receipt = store.put('Z6', CASE_KIND, mid, key, payload, 'resolution', expected_version=entry['version'],
                            active_guard=guard)
        store.audit(mid, actor, 'case_transition', key, details)
    return {**entry, **receipt, 'payload': payload}


def repair_transition_audit(store: ZoneStore, entry: dict) -> None:
    """Complete a transition written by a version that committed the state and its audit separately."""
    receipt = entry['payload'].get('transition_receipt')
    if not receipt:
        return
    mid, key = entry['merchant_id'], entry['key']
    if not any(row['action'] == 'case_transition' and row['detail'] == receipt['detail']
               for row in store.audit_trail(mid, key)):
        store.audit(mid, receipt['actor'], 'case_transition', key, receipt['detail'])
