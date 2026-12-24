"""Local, read-only projection of the evidence versions attached to a proposal."""
from backend.governance import agreements, policy_sources


def _versioned(store, zone, kind, mid, ref):
    key, sep, revision = ref.rpartition('@')
    if not key or not sep or not revision.isdecimal() or len(revision) > 9 or int(revision) < 1:
        return None
    row = store.get(zone, kind, mid, key, int(revision))
    if row and row.get('merchant_id') == mid and row.get('version') == int(revision):
        return row
    return None


def _clause(store, mid, ref):
    kind, _, anchor = ref.partition(':')
    if kind == agreements.KIND:
        row = _versioned(store, 'Z9', kind, mid, anchor)
        if row and row['agreement_id'] == anchor.rsplit('@', 1)[0] and row['status'] == 'approved':
            return {field: row[field] for field in ('document', 'reference', 'version', 'excerpt', 'code')}
    elif kind == policy_sources.KIND:
        source_id, _, clause = anchor.partition('/')
        clause_id, _, revision = clause.rpartition('@')
        row = _versioned(store, 'Z9', kind, mid, f'{source_id}@{revision}')
        if row and row['id'] == source_id:
            for entry in row['clauses']:
                if entry['id'] == clause_id and entry['status'] in policy_sources.VERIFIED:
                    return dict(document=row['title'], reference=entry['reference'], version=row['version'],
                                excerpt=entry['excerpt'], code=entry['code'], page=entry['page'])
    return None


def review_basis(store, mid, plan):
    snapshot = plan.get('review_basis') or {}
    terms = list(snapshot.get('catalog', []))
    knowledge, missing = [], []
    for ref in snapshot.get('terms', plan.get('policy_sources', [])):
        if not isinstance(ref, str) or not ref.startswith(('contract_amendment:', 'policy_source:')):
            continue
        clause = _clause(store, mid, ref)
        if clause:
            terms.append(clause)
        else:
            missing.append(ref)
    for ref, role in snapshot.get('knowledge', dict.fromkeys(plan.get('knowledge_used', []), 'cited')).items():
        row = _versioned(store, 'Z11', 'item', mid, ref)
        if not row or row['item_id'] != ref.rpartition('@')[0] or row['status'] != 'active':
            missing.append(ref)
            continue
        knowledge.append(dict(ref=ref, role=role, statement=row['statement'], tier=row['tier']))
    return dict(terms=terms, knowledge=knowledge, missing=missing, legacy=not snapshot)
