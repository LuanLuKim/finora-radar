"""Bind a confirmed note to the versions of private clauses in its merchant scope."""
from backend.governance.agreements import records


def relevant_versions(rows, subject, refs):
    """Use the same transaction scope as Policy. A generic business goal is not a contract note."""
    versions = {}
    for row in rows:
        if row['status'] != 'approved' or row.get('source_kind', 'private_contract') != 'private_contract':
            continue
        cases = set(row.get('affected_cases') or [row['case_key']])
        if not cases or (subject.get('case_key') and subject['case_key'] not in cases):
            continue
        fields = {'partner': 'provider_code', 'method': 'method_code', 'rail': 'rail_code', 'code': 'code'}
        if any(subject.get(field) and subject[field] != row.get(target) for field, target in fields.items()):
            continue
        bound = any(subject.get(field) for field in ('case_key', 'partner', 'code', 'rail'))
        if bound or any(ref.split('@')[0] in {row['contract_id'], 'contracts:' + row['contract_id']}
                        or ref.split('@')[0].removeprefix('case:') in cases for ref in refs):
            versions[row['agreement_id']] = row['version']
    return versions


def pin(store, mid, subject, refs):
    return relevant_versions(records(store, mid), subject, refs)
