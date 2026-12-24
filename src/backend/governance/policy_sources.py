"""C11 persists scoped source revisions and their reviews, never an entitlement or a signature."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json

from backend.shared_state.errors import VersionConflict
from .authz import require
from .policy_gate import is_procedure, requires_recheck

KIND = 'policy_source'


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def records(store, mid):
    return [entry['payload'] for entry in store.list('Z9', KIND, mid)]


def state(rows, contract_id):
    return fingerprint(sorted((r['id'], r['version']) for r in rows if r['contract_id'] == contract_id))


def eligible(row, clause, scope):
    if row['contract_id'] != scope['contract_id'] or clause['code'] not in ['GENERAL', *scope['codes']]:
        return False
    terms = clause['terms']
    return terms.get('effective_from', '') <= scope['transaction_date'] <= terms.get('effective_to', '9999-12-31')


def guidance(rows, scope):
    """Only procedural labels a named owner approved. An automatic read is a proposal, however well it scored.

    No unpublished amounts, dates or free text.
    """
    if not scope:
        return []
    results = []
    disputed = {ref for row in rows if row['source_kind'] == 'private_contract' and row['scope_verified']
                for c in row['clauses'] if c['status'] != 'rejected' and eligible(row, c, scope)
                for ref in c.get('conflicts', [])}
    for row in rows:
        if row['source_kind'] != 'private_contract' or not row['scope_verified'] or row['id'] in disputed:
            continue
        for c in row['clauses']:
            if (c['status'] != 'reviewed' or not c.get('reviewed_by') or not eligible(row, c, scope) or c.get('conflicts')
                    or not c['period_verified'] or not c['terms'].get('effective_from') or c['financial_terms']
                    or set(c['terms']) - {'evidence', 'contact', 'effective_from', 'effective_to', 'signed_on'}):
                continue
            if not is_procedure(c) or c['decision']['verdict'] == 'block':
                continue
            tip = dict(code=c['code'], ref=f"policy_source:{row['id']}/{c['id']}@{row['version']}",
                       evidence=c['terms'].get('evidence', []))
            if c['terms'].get('contact'):
                tip['contact'] = c['terms']['contact']
            results.append(tip)
    return sorted(results, key=lambda x: x['ref'])


def stamp(rows, scope):
    return fingerprint(guidance(rows, scope))


def can_review(row, clause, principal, release_id):
    # A scanned or disputed PDF needs the full transcript review. A checked native quote can be approved alone.
    pending = (clause['status'] == 'auto_verified' and not requires_recheck(clause)
               or clause['status'] == 'needs_review' and row.get('format') != 'pdf')
    return (principal.explicit and principal.roles.get(row['merchant_id']) == 'owner'
            and row['added_by'] != principal.account_id and pending
            and principal.account_id not in row.get('authors', ())
            and row['release_id'] == release_id and row['source_kind'] == 'private_contract')


def view(row, principal, release_id):
    require(principal, row['merchant_id'], 'investigate')
    result = deepcopy(row)
    result['independent_reviewer'] = (principal.explicit and principal.roles.get(row['merchant_id'])=='owner'
                                     and principal.account_id not in row.get('authors',[row['added_by']])
                                     and row['release_id']==release_id)
    for clause in result['clauses']:
        clause['can_review'] = can_review(row, clause, principal, release_id)
    return result


def save_transcript_draft(store,mid,principal,row,saved,revision):
    require(principal,mid,'propose')
    if not principal.explicit or saved['actor']!=principal.account_id or row['merchant_id']!=mid:
        raise PermissionError('draft author outside scope')
    store.put('Z9','policy_transcript_draft',mid,row['id']+'-'+str(row['version']),saved,'governance',
              expected_version=revision,active_guard=dict(zone='Z9',kind=KIND,key=row['id'],version=row['version']),
              expected_release_id=row['release_id'])


def save_correction(store, mid, principal, row, *, draft_version=0):
    require(principal, mid, 'propose')
    if not principal.explicit or row['merchant_id'] != mid or principal.account_id not in row['authors']:
        raise PermissionError('incorrect author')
    return _save(store, mid, principal, row, 'policy_transcript_corrected',
                 dict(transcript=row['transcript'], contract_id=row['contract_id']), draft_version=draft_version)


def _save(store, mid, principal, row, event, detail, *, draft_version=0):
    key = row['id']
    # Draft and source advance in opposite directions. Whichever wins the
    # transaction invalidates the stale writer, even on another API worker.
    guard = None
    if row['version'] > 1 and row['source_kind']=='private_contract' and row['format']=='pdf':
        guard = dict(zone='Z9', kind='policy_transcript_draft', key=key+'-'+str(row['version']-1),
                     version=draft_version)
    store.require_active_release(mid, row['release_id'])
    store.put('Z9', KIND, mid, key, row, 'governance', expected_version=row['version'] - 1,
              expected_release_id=row['release_id'], active_guard=guard)
    store.audit(mid, principal.account_id, event, key, dict(detail, version=row['version'], sha256=row['sha256']))
    return row


def publish(store, mid, principal, row, observed):
    require(principal, mid, 'propose')
    if not principal.explicit or row['merchant_id'] != mid or row['added_by'] != principal.account_id:
        raise PermissionError('source author outside scope')
    with store.transaction(mid):
        if state(records(store, mid), row['contract_id']) != observed:
            raise VersionConflict('source set changed during processing')
        return _save(store, mid, principal, row, 'policy_source_indexed',
                     dict(contract_id=row['contract_id'], clauses=len(row['clauses'])))


def review(store, mid, principal, source_id, body, *, proof=None):
    if require(principal, mid, 'approve_2') != 'owner' or not principal.explicit:
        raise PermissionError('owner required')
    if body.get('decision') in ('approve_document','return_document'):
        from .agreements import _text
        if set(body)-{'checked'} != {'release_id','version','sha256','decision','compared','note'} or type(body['version']) is not int:
            raise ValueError('invalid review')
        with store.transaction(mid):
            row = deepcopy(store.get('Z9',KIND,mid,source_id))
            if not row or row['source_kind']!='private_contract' or row['format']!='pdf':
                raise KeyError(source_id)
            if any(body[k]!=row[k] for k in ('release_id','version','sha256')) or row['superseded']:
                raise VersionConflict('source changed')
            if not view(row,principal,body['release_id'])['independent_reviewer']:
                raise PermissionError('independent review required')
            if row.get('transcription_status') in ('returned','reviewed'):
                raise VersionConflict('already decided')
            approved = body['decision']=='approve_document'
            if approved and (proof is None or not row.get('transcript') or body['compared'] is not True or not row['contract_id']):
                raise ValueError('review full transcription first')
            if store.get('Z9','policy_transcript_draft',mid,source_id+'-'+str(row['version'])):
                raise VersionConflict('pending draft')
            if approved:
                row['reviewed_fields']=proof
            if not approved:
                row['return_note'] = _text(body['note'],300)
            row.update(transcription_status='reviewed' if approved else 'returned',checked_by=principal.account_id,
                       checked_at=utcnow(),version=row['version']+1)
            for clause in row['clauses']:
                if clause['status']=='needs_review' and approved:
                    clause.update(status='reviewed',reviewed_by=principal.account_id,reviewed_at=row['checked_at'],
                                  reasons=['Đã rà toàn văn. Áp dụng điều kiện vẫn cần phụ lục riêng.'])
            return _save(store,mid,principal,row,'policy_transcript_reviewed',
                         dict(decision=body['decision'],transcript=row.get('transcript')))
    if (set(body) - {'sha256', 'compared'} != {'release_id', 'version', 'clause_id', 'decision'} or type(body['version']) is not int
            or body['decision'] not in ('approve', 'reject')):
        raise ValueError('invalid review')
    with store.transaction(mid):
        row = deepcopy(store.get('Z9', KIND, mid, source_id))
        if not row:
            raise KeyError(source_id)
        if row['version'] != body['version'] or row['release_id'] != body['release_id']:
            raise VersionConflict('source changed')
        clause = next((c for c in row['clauses'] if c['id'] == body['clause_id']), None)
        if not clause:
            raise KeyError(body['clause_id'])
        if not can_review(row, clause, principal, body['release_id']):
            raise PermissionError('independent review required')
        approved = body['decision'] == 'approve'
        if approved and (clause['method'] == 'ocr' or clause.get('edited_by') or row['format'] == 'pdf'):
            if body.get('compared') is not True or body.get('sha256') != row['sha256'] or not row['contract_id']:
                raise ValueError('review the original and confirm the contract first')
        clause.update(status='reviewed' if approved else 'rejected', reviewed_by=principal.account_id,
                      reviewed_at=utcnow(), reasons=['Đã rà trích dẫn. Thay đổi quyền hoặc số tiền vẫn cần phụ lục.'
                                                    if approved else 'Chủ cửa hàng đã loại đoạn trích này.'])
        row['version'] += 1
        return _save(store, mid, principal, row, 'policy_clause_reviewed',
                     dict(clause_id=clause['id'], decision=body['decision']))
