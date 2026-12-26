"""Trusted in-process channel path. Normalize using the same schema as human imports."""
import base64
import csv
import io
from collections import Counter, defaultdict
from datetime import date
from copy import deepcopy
from dataclasses import dataclass, replace
from backend.common.canonical import digest
from backend.shared_state.errors import VersionConflict
from backend.data_integration.merchant_files import to_fields, payment_aliases
from backend.data_integration.models import CoverageStatus, Window

from backend.data_integration.merchant_files import BTC_PROFILE, schema
from backend.data_integration.workbooks import MAX_FILE_BYTES

STEPS = {
    'sales_orders': ('fulfillment_status','in_transit','delivered','delivered_at'),
    'refunds': ('status','pending','completed','completed_at'),
    'cod_shipments': ('remittance_status','pending','remitted','remitted_at'),
}


def classify(name, before, after, old, new):
    if type(new) is not int or new <= 0:
        return 'review'
    if old is not None and new < old:
        return 'old'
    if before is None:
        return 'add'
    if before == after:
        return 'duplicate'
    if name in STEPS and old is not None and new > old:
        field, original, target, stamp = STEPS[name]
        changed = {k for k in before.keys() | after.keys() if before.get(k)!=after.get(k)}
        if (before.get(field)==original and after.get(field)==target and after.get(stamp)
                and not before.get(stamp) and changed=={field, stamp}):
            start = before.get({'sales_orders':'order_time','cod_shipments':'picked_at','refunds':'requested_at'}[name])
            if start and after[stamp] < start:
                return 'review'
            return 'advance'
    return 'review'


def invalid_lots(headers, lines):
    totals = defaultdict(list)
    for line in lines:
        totals[line['settlement_id']].append(line)
    bad = set()
    for row in headers:
        sid = row['settlement_id']
        parts = totals.pop(sid, [])
        amounts = [p['amount_vnd'] for p in parts]
        if (not parts or sum(amounts)!=row['net_vnd']
                or any(p.get('provider_code')!=row.get('provider_code') for p in parts)
                or row.get('gross_credit_vnd') not in (None,sum(max(0,v) for v in amounts))
                or row.get('gross_debit_vnd') not in (None,sum(max(0,-v) for v in amounts))):
            bad.add(sid)
    return bad | totals.keys()


def csv_files(tables):
    files = []
    groups = defaultdict(list)
    for name, rows in tables.items():
        for row in rows:
            groups[name,tuple(sorted(row))].append(row)
    for (name,keys),rows in groups.items():
        if set(keys) - {f['key'] for f in schema(name)}:
            raise ValueError('Unexpected source column')
        def encode(values):
            stream = io.StringIO()
            csv.writer(stream).writerow(values)
            return stream.getvalue().encode()
        header = encode(keys)
        def finish(data):
            if len(files)>=12 or len(data)>MAX_FILE_BYTES:
                raise ValueError('Split the fetch window before publishing')
            files.append(dict(source=name, data=base64.b64encode(data).decode(), correction=True,
                              mapping={k:i for i,k in enumerate(keys)}))
        buf, count = bytearray(header), 0
        for row in rows:
            line = encode([row.get(k) for k in keys])
            if count and (count==10000 or len(buf)+len(line)>MAX_FILE_BYTES):
                finish(buf)
                buf, count = bytearray(header), 0
            buf.extend(line)
            count += 1
        finish(buf)
    return files


@dataclass
class Plan:
    state: dict
    files: list
    coverage: dict
    channel_id: str
    counts: Counter
    version: int = 0
    fetched_at: str = ''
    decision: dict | None = None


PARENT = {'payments':('sales_orders','order_id'), 'cod_shipments':('sales_orders','order_id'),
          'refunds':('payments','payment_id'), 'settlement_lines':('settlements','settlement_id')}
ORDER = ('sales_orders','payments','refunds','cod_shipments','settlements','settlement_lines','bank_statement')


def coverage_for(snapshot, state, required, cutoff):
    result = {}
    for name in set().union(*required.values()):
        base = snapshot.coverage[name]
        sources = [state['through'].get(c) for c,tables in required.items() if name in tables]
        waiting = sum(q['source']==name and q['reason']!='future' for q in state['pending'])
        end = min(cutoff,date.fromisoformat(min(sources))) if all(sources) else None
        start = (base.declared_window or BTC_PROFILE.declared_window).start
        window = Window(start,end) if end and end>=start else None
        complete = bool(window and not waiting)
        status = CoverageStatus.COMPLETE if complete else CoverageStatus.PARTIAL
        reasons = () if complete else ('ROWS_QUARANTINED',) if waiting else ('SOURCE_MISSING',)
        result[name] = replace(base,status=status,expected=True,attested_complete=complete,
                               declared_window=Window(start,cutoff),usable_window=window,
                               reasons=reasons,rows_quarantined=waiting)
    return result


def prepare(snapshot, previous, channel, batch, cutoff, required, *, decision=None):
    """Stage observations at the cutoff, retaining future versions and contested changes in Z1."""
    if set(batch.tables)!=set(required[channel]) or not set(batch.tables)<=set(ORDER):
        raise ValueError('Missing or unexpected channel tables')
    state = deepcopy(previous) if previous else dict(through={},versions={},pending=[],cursors={},decisions={})
    counts = Counter()
    mid = snapshot.merchant_id
    state['cursors'][channel] = batch.next_cursor
    if batch.complete_through:
        state['through'][channel] = max(state['through'].get(channel,''),batch.complete_through.isoformat())
    existing = {s:{r.key:r.fields for r in snapshot.records(s)} for s in ORDER}
    existing['payments'].update({k:existing['payments'][v] for k,v in payment_aliases(
        snapshot.records('payments'),mid).items()})
    waiting, incoming = [], defaultdict(dict)
    # Scope a review to both the incoming observation and the exact row shown.
    # A manual correction can arrive between quarantine, approval and a CAS retry.
    revisions = {(s,r.key):r.revision for s in ORDER for r in snapshot.records(s)}

    def stage(name,key,version,row,prior=None):
        pin = digest([revisions.get((name,key)),existing[name].get(key)])
        uid = digest([channel,name,key,version,row,pin])
        if decision and prior==decision['id'] and prior!=uid:
            raise VersionConflict('Target changed since review')
        incoming[name][uid] = dict(id=uid,channel=channel,source=name,key=key,
                                   version=version,row=row,target_digest=pin)

    for q in state['pending']:
        if q['channel']!=channel:
            waiting.append(q)
        else:
            stage(q['source'],q['key'],q['version'],q['row'],q['id'])
    for name, rows in batch.tables.items():
        spec = BTC_PROFILE.spec(name)
        for row in rows:
            if row.get('merchant_id')!=mid:
                raise PermissionError('Wrong merchant')
            key = '|'.join(str(row.get(k,'')) for k in spec.key_fields)
            identity = name+'|'+key
            ver = batch.versions.get(identity)
            stage(name,key,ver,row)
    accepted = defaultdict(list)
    candidates = {}
    versions = state['versions'].setdefault(channel,{})
    for name in ORDER:
        spec = BTC_PROFILE.spec(name)
        groups = defaultdict(list)
        for q in incoming[name].values():
            if q['id'] in state['decisions'] and not state['decisions'][q['id']]['accept']:
                counts['rejected'] += 1
            elif type(q['version']) is int and q['version']>cutoff.timestamp():
                waiting.append(dict(q,reason='future'))
            else:
                groups[q['key']].append(q)
        for key, group in groups.items():
            identity = name+'|'+key
            old = versions.get(identity)
            original = existing[name].get(key)
            if decision and any(q['id']==decision['id'] for q in group):
                state['decisions'][decision['id']] = decision
                if not decision['accept']:
                    group = [q for q in group if q['id']!=decision['id']]
            active = [q for q in group if old is None or type(q['version']) is not int or q['version']>=old]
            counts['old'] += len(group)-len(active)
            if not active:
                continue
            q = active[0]
            if len(active)>1:
                waiting.extend(dict(item,reason='version_conflict') for item in active)
                continue
            row = q['row']
            try:
                allowed = {f['key'] for f in schema(name)}
                if not row.keys()<=allowed or any(isinstance(v,(bool,float)) for v in row.values()):
                    raise ValueError('Invalid schema or precision')
                if any(not isinstance(v,str) for k,v in row.items() if k.endswith('_id') and v is not None):
                    raise ValueError('Identifiers must be text')
                fields = to_fields(spec,{k:i for i,k in enumerate(row)},
                                   [str(v) if v is not None else '' for v in row.values()],mid,cutoff)
                if key!='|'.join(str(fields[k]) for k in spec.key_fields):
                    raise ValueError('Unstable identity')
            except (ValueError,TypeError,KeyError) as exc:
                waiting.append(dict(q,reason='invalid',error=str(exc)))
                continue
            if name in PARENT:
                parent, col = PARENT[name]
                if fields.get(col) not in existing[parent]:
                    waiting.append(dict(q,reason='parent'))
                    continue
            after = {**(original or {}),**fields}
            action = classify(name,original,after,old,q['version'])
            if action=='review' and not (decision and decision['id']==q['id'] and decision['accept']
                                         and type(q['version']) is int and q['version']>0):
                waiting.append(dict(q,reason='review'))
                continue
            counts[action] += 1
            existing[name][key] = after
            candidates[name,key] = (q,action)
    invalid = invalid_lots(existing['settlements'].values(),existing['settlement_lines'].values())
    for (name,key),(q,action) in candidates.items():
        if name in ('settlements','settlement_lines') and q['row']['settlement_id'] in invalid:
            waiting.append(dict(q,reason='lot_total'))
            continue
        versions[name+'|'+key] = q['version']
        if action!='duplicate':
            accepted[name].append(q['row'])
    if decision and decision['accept'] and any(q['id']==decision['id'] for q in waiting):
        raise ValueError('Resolve conflicts and validate the row before accepting it')
    state['pending'] = waiting
    coverage = coverage_for(snapshot,state,required,cutoff.date())
    return Plan(state,csv_files(accepted),coverage,channel,counts,decision=decision)


def commit(api,mid,actor,head,plan,publication,checkpoint):
    from backend.data_integration.channels.state import save
    from backend.governance.authz import require
    with api.db.transaction():
        require(api.principal(actor),mid,'import')
        if plan.decision:
            require(api.principal(plan.decision['actor']),mid,'investigate')
        rid = head['release_id']
        if publication:
            api.db.publish(mid,publication)
            rid = publication['view']['release_id']
            checkpoint('published')
        checkpoint('before_cursor')
        save(api.db,mid,plan.version,plan.state,rid)
    checkpoint('committed')
