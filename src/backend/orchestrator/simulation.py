"""Bound, synthetic outcome replay; never posts to a real payment rail."""
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

from backend.common.canonical import digest, to_plain
from backend.data_integration.evidence import EvidenceBinding, EvidenceCandidate, prepare_evidence
from backend.data_integration.snapshot import snapshot_digest
from backend.financial_intelligence.engine import evaluate
from backend.resolution import api as resolution
from backend.resolution.outcome import VerifiedOutcome, classify
from backend.financial_intelligence.publication import release_body


def replay_outcome(api, mid, case_key, principal):
    store = api.workflow.store
    ctx, release = api.binding(mid)
    entry = store.get_entry('Z6', 'CaseLifecycle', mid, case_key)
    case = resolution.get_case(store, mid, case_key, principal)
    if case and case['status'] == 'resolved' and (case['outcome'] or {}).get('simulated'):
        return case['outcome']
    if not case or case['status'] not in {'watching', 'no_action', 'sent_simulated', 'handed_off', 'awaiting_response'}:
        raise ValueError('case must be waiting or already handed off')
    proposal = case['proposal']
    if not proposal or proposal['release_id'] != release.release_id:
        raise ValueError('proposal release changed')
    obligations = [item for item in release.obligations if item.obligation_id in proposal['obligation_ids']]
    amount = proposal['recoverable_vnd'] or case['case_ref']['amount_at_stake_vnd']
    if type(amount) is not int or amount < 0 or not obligations:
        raise ValueError('no bound amount or obligations')
    handoff = case['handoff']
    cut = ctx.as_of + timedelta(days=1)
    if handoff:
        cut = max(cut, datetime.fromisoformat(handoff['at']) + timedelta(seconds=1))
    token = digest([release.release_id, case_key, proposal['version']])
    binding = EvidenceBinding(token, mid, proposal['proposal_id'], 'outcome')
    document = (f'simulated,proposal_id,action_kind,amount_vnd,effective_at\n'
                f'true,{proposal["proposal_id"]},{proposal["action_kind"]},{amount},{cut.isoformat()}\n')
    receipt = prepare_evidence(mid, 'simulated-outcome.csv', document.encode(), token,
                               SimpleNamespace(verify=lambda value, at: binding if value == token else None),
                               token, cut)
    if not isinstance(receipt, EvidenceCandidate):
        raise ValueError('simulation evidence intake rejected')
    evidence = to_plain(receipt.evidence)
    snapshot = replace(ctx.snapshot, evidence_refs=(*ctx.snapshot.evidence_refs, evidence),
                       artifacts=(*ctx.snapshot.artifacts, receipt.evidence.artifact))
    snapshot.snapshot_digest = snapshot_digest(snapshot)
    replay_ctx = replace(ctx, snapshot=snapshot, as_of=cut, previous_release=release,
                         outcome_evidence_inputs=(evidence,))
    replay = evaluate(replay_ctx)
    artifact_key = receipt.evidence.evidence_id
    if not store.get('Z10', 'simulation_evidence', mid, artifact_key):
        store.put('Z10', 'simulation_evidence', mid, artifact_key,
                  dict(evidence=evidence, document=document, simulated=True,
                       snapshot_digest=snapshot.snapshot_digest, replay_release_id=replay.release_id),
                  'orchestrator', 0)
    api.db.put_release(replay.release_id, {**release_body(replay), 'may_activate': False, 'payload': {
        **to_plain(replay), 'event_intents': [], 'may_activate': False, 'simulated': True}})
    verified = VerifiedOutcome(amount, cut, request_ref=handoff['handoff_id'] if handoff else None,
                               simulated=True, evidence_refs=(artifact_key,))
    attribution = classify(verified, handoff)
    outcome = dict(case_key=case_key, release_id=replay.release_id, as_of=replay.as_of,
                   attribution=attribution, amount_vnd=amount, recovered_vnd=0,
                   evidence_refs=[artifact_key], simulated=True, effective_at=cut.isoformat())
    resolution.record_simulated_outcome(store, mid, case_key, outcome, entry['version'])
    api.workflow.drain(ctx, release)
    return outcome
