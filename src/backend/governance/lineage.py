"""Version-pinned audit projections. Only identifiers leave the financial release."""
from backend.agents.pii import mask_pii


def finding_links(findings, trace=()):
    rows = [dict(finding_key=f.finding_key, version=f.version, evidence_refs=list(f.evidence))
            for f in findings]
    refs = {ref for step in trace for ref in step.source_refs}
    return links(rows, refs)


def links(rows, refs):
    return dict(findings=rows, finding_keys=[row['finding_key'] for row in rows],
                evidence_refs=sorted(set(refs).union(*(row['evidence_refs'] for row in rows))))


def proposal_links(store, mid, key, version):
    payload = store.get('Z5', 'proposal', mid, key, version)
    if not payload:
        return {}
    rid = payload.get('release_id')
    lineage = payload.get('lineage')
    if not lineage:
        lineage = historical_links(store, mid, key, rid, payload.get('evidence_refs', ()))
    return dict(**lineage, release_id=rid, proposal_id=payload['proposal_id'], proposal_version=version,
                policy_id=payload.get('policy_id'), action_code=payload.get('action_code'),
                amount_basis=payload.get('amount_basis'), obligation_ids=payload.get('obligation_ids', []))


def historical_links(store, mid, key, rid, refs=()):
    """Pre-migration rows must never borrow the current case or the latest release."""
    rows = []
    if rid:
        keys = next((v['payload']['case_ref']['finding_keys']
                     for v in store.history('Z6', 'CaseLifecycle', mid, key)
                     if v['payload']['case_ref']['release_id'] == rid), [])
        release = store.archived_release(mid, rid) if keys else None
        if release:
            rows = [dict(finding_key=f['finding_key'], version=f['version'], evidence_refs=f['evidence'])
                    for f in release['findings'] if f['merchant_id'] == mid and f['finding_key'] in keys]
            if len(rows) != len(keys):
                rows = []
    result = links(rows, refs)
    if not rows or not result['evidence_refs']:
        result['evidence_unavailable'] = True
    return result


def signers(store, mid, key, version, proposal_id):
    approvals = store.get('Z9', 'approvals', mid, f'{version}:{key}') or {}
    return [dict(actor=r['actor'], name=r.get('actor_name', r['actor']), step=r['step'],
                 role=r['role'], decision=r['decision'], at=r['at'])
            for r in approvals.get('records', ()) if r['proposal_version'] == version
            and r['proposal_id'] == proposal_id]


def case_audit(store, mid, key, version=None):
    cache = {}

    def binding(v):
        if v not in cache:
            detail = proposal_links(store, mid, key, v)
            if not detail:
                raise KeyError('proposal version not found')
            records = signers(store, mid, key, v, detail['proposal_id'])
            cache[v] = dict(detail, signers=records,
                            approver_names=[r['name'] for r in records if r['decision'] == 'approve'])
        return cache[v]

    if version is not None:
        binding(version)
    result = []
    for event in store.audit_trail(mid, key):
        d = event['detail']
        v = d.get('proposal_version') or (d.get('version') if event['action'] == 'proposal_validated' else None)
        if version is not None and version != v:
            continue
        detail = dict(d)
        if v:
            detail.update(binding(v))
        elif d.get('release_id') and not d.get('finding_keys'):
            detail.update(historical_links(store, mid, key, d['release_id']))
        detail.setdefault('approver_names', [])
        result.append(dict(event, detail=mask_pii(detail)))
    return result
