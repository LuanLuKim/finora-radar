"""Trusted publisher only. Persist the account ledger and every affected v1 packet atomically."""
from copy import deepcopy

from backend.common.canonical import digest
from .reconciliation import SOURCES, instant, reconcile, text, validate, resolve_reference


def _id(row):
    return digest([row['source_id'],row['row_id']])


def _merge(state, rows, mid, account, now, approved):
    observations = state['rows']
    pending = state['pending']
    prior=set(observations)
    for row in sorted(rows,key=lambda r:(r['revision'],digest(r))):
        validate(row,mid,account)
        if instant(row['at'])>now:
            raise ValueError('Future observation')
        key = _id(row)
        old = observations.get(key)
        if old is None:
            observations[key]=row
            continue
        if key not in prior and old!=row and row['revision']==old['revision']:
            raise ValueError('No trusted version for this row')
        if row['revision']<old['revision'] or old==row:
            continue
        if row['origin_period']!=old['origin_period'] or row.get('settlement_id')!=old.get('settlement_id'):
            raise ValueError('Cannot move an identity to another obligation')
        if row['revision']>old['revision'] and dict(old,revision=row['revision'])==row and key not in pending:
            observations[key]=row
            continue
        changes = pending.setdefault(key,{})
        changes[digest(row)] = row
    for key,receipt in approved.items():
        # An approval binds all disputed versions and the current target. A conflict
        # at the same revision needs a later verified row, never a last-writer win.
        if key not in pending and state.get('approved',{}).get(key)==receipt:
            continue
        if key not in pending or receipt.get('selected') not in pending[key]:
            raise ValueError('Unknown verification')
        old,changes = observations[key],pending[key]
        selected = changes[receipt['selected']]
        if (digest([old,changes])!=receipt['pin'] or not text(receipt.get('actor'))
                or selected['revision']<=old['revision'] or
                any(v!=selected and v['revision']>=selected['revision'] for v in changes.values())):
            raise ValueError('Stale or ambiguous verification')
        observations[key]=selected
        del pending[key]


def _reviews(packet, state):
    rows=state['rows']
    ids={_id(e) for e in packet['evidence']}
    review={}
    sid=packet['key']['business_id']
    header=next(rows[key] for key in ids if rows[key]['source_id']==SOURCES[0])
    def affects(row):
        if row['source_id']!=SOURCES[2] or row['origin_period']!=header['origin_period']:
            return False
        ref=resolve_reference(row,{sid:header.get('reference')},state['as_of'],state['rules'])
        return bool(ref['target'] or row.get('related_id')==sid or
                    any(p.get('settlement_id')==sid for p in row.get('parts',())))
    for key,changes in state['pending'].items():
        original=rows[key]
        if key in ids or any(affects(row) for row in changes.values()):
            review[key]=digest([original,changes])
            packet['alternatives'].extend(dict(row_id=r['row_id'],revision=r['revision'],
                reason='source_changed',digest=h) for h,r in sorted(changes.items()))
    if review:
        packet.update(reason='source_changed',disposition='review_change',next_check_at=None,
                      evidence_digest=digest([packet['evidence_digest'],review]))


def publish(db, shop_id, source_account, rows, coverage, as_of, *, release_id, rules=(), approved=None, review_limits=None, rank_model=None, order_issues=None):
    """Incremental facts, full coverage and active rules. D authenticates trusted configuration."""
    now=instant(as_of)
    account_key=digest(text(source_account))
    text(release_id)
    text(shop_id)
    with db.transaction():
        head=db.get_artifact(shop_id,'Z3','ReconciliationLedger',account_key)
        previous=head['payload'] if head else None
        state=deepcopy(previous) if head else dict(rows={},pending={})
        if head and instant(state['as_of'])>now:
            raise ValueError('Cannot backdate active evidence')
        coverage=sorted(coverage,key=lambda c:c['source_id'])
        rules=sorted(rules,key=lambda r:r['rule_id'])
        _merge(state,rows,shop_id,source_account,now,approved or {})
        result=reconcile(shop_id,source_account,state['rows'].values(),coverage,as_of,rules=rules)
        if review_limits is not None:
            from .reference_rank import review
            review(result,state['rows'].values(),review_limits,rank_model)
        state.update(as_of=as_of,coverage=coverage,rules=list(rules),trace=result['trace'],
                     unallocated=result['unallocated'],approved={**state.get("approved",{}),**(approved or {})},release_id=release_id)
        def save(kind,key,body,version):
            db.put_artifact(shop_id,'Z3',kind,key,dict(author='financial_intelligence',
                payload=body,expected_version=version,expected_release_id=release_id))
        if head and instant(previous['as_of'])==now and previous!=state:
            raise ValueError('Changed evidence needs a later observation instant')
        if not head or previous!=state:
            save('ReconciliationLedger',account_key,state,head['version'] if head else 0)
        saved=[]
        for packet in result['packets']:
            if issues := (order_issues or {}).get(packet['key']['business_id']):
                packet['alternatives'].extend(issues)
                packet.update(disposition='investigate',reason='order_conflict',next_check_at=None,
                              evidence_digest=digest([packet['evidence_digest'],issues]))
            _reviews(packet,state)
            uid=digest(packet['key'])
            prior=db.get_artifact(shop_id,'Z3','Reconciliation',uid)
            if prior:
                old=prior['payload']
                if dict(packet,revision=old['revision'],as_of=old['as_of'])==old:
                    saved.append(old)
                    continue
                packet['revision']=old['revision']+1
            save('Reconciliation',uid,packet,packet['revision']-1)
            saved.append(packet)
        return saved
