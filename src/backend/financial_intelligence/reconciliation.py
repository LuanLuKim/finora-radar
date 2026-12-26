"""Pure, account-scoped reconciliation. Input contains only attested business facts."""
from collections import Counter, defaultdict
from datetime import datetime, time
from zoneinfo import ZoneInfo

from backend.common.canonical import digest, to_plain

SOURCES = ('settlements', 'settlement_lines', 'bank_statement')


def instant(value):
    if not isinstance(value, str):
        raise ValueError('Expected ISO instant')
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError('Timezone required')
    return dt


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Missing identifier')
    return value


def money(value):
    if type(value) is not int:
        raise ValueError('Integer VND required')
    return value


def validate(row, mid, account):
    if row.get('shop_id') != mid or row.get('source_account') != account:
        raise PermissionError('Outside publication scope')
    if row.get('currency') != 'VND' or row.get('source_id') not in SOURCES:
        raise ValueError('Unsupported source or currency')
    if money(row.get('revision')) < 1:
        raise ValueError('Invalid revision')
    text(row.get('row_id'))
    text(row.get('origin_period'))
    instant(row.get('at'))
    if row['source_id'] == SOURCES[1]:
        text(row.get('settlement_id'))
        text(row.get('line_type'))
    for field in ('reference','alternate_reference','related_id','reversal_of','allocation_ref','charge_id','transaction_id'):
        if row.get(field) is not None:
            text(row[field])
    for field in ('expected_vnd','net_vnd','gross_credit_vnd','gross_debit_vnd','amount_vnd'):
        if row.get(field) is not None:
            money(row[field])


def _coverage(coverage, now):
    known = {}
    for c in coverage:
        sid = text(c.get('source_id'))
        if sid in known or type(c.get('complete')) is not bool:
            raise ValueError('Invalid coverage')
        through = c.get('through')
        if (through is not None and instant(through) > now) or (through is None and c['complete']):
            raise ValueError('Inconsistent coverage')
        known[sid] = dict(source_id=sid, complete=c['complete'], through=through)
    for name in SOURCES:
        known.setdefault(name,dict(source_id=name,complete=False,through=None))
    return [known[k] for k in sorted(known)]


def _numeric(code, prefix):
    # Strict ASCII, literal prefix, no integer parsing or silent trimming.
    if code and code.startswith(text(prefix)):
        tail = code[len(prefix):]
        if tail.isascii() and tail.isdecimal():
            return tail.lstrip('0') or '0'
    return None


def _transform(code, op, value):
    if op == 'numeric_alias':
        if not isinstance(value, dict) or value.keys() != {'source', 'target'}:
            raise ValueError('Both issuer prefixes are required')
        return _numeric(code, value['source'])
    if op == 'prefix':
        return text(value) + code
    if op == 'mapping':
        return value.get(code)
    if op == 'width' and type(value) is int and 0 < value <= 64:
        return code.zfill(value) if code.isascii() and code.isdigit() else None
    if op == 'trim' and value is True:
        return code.strip()
    if op == 'casefold' and value is True:
        return code.casefold()
    raise ValueError('Unsupported rule')


def resolve_reference(row, targets, as_of, rules=(), *, declared=None, level=3):
    """Keep the original and every destination, even when a later rule contradicts an exact hit."""
    codes = [row.get('reference')]
    strict = row.get('kind') == 'compensation'
    if not strict:
        codes.append(row.get('alternate_reference'))
    hits, tried, path = set(), ['exact'], []
    def compare(op, value, label):
        for raw in filter(None, codes):
            code = _transform(raw,op,value) if op else raw
            if not code:
                continue
            for key, ref in targets.items():
                if op == 'numeric_alias':
                    ref = _numeric(ref, value['target'])
                if ref and op in ('trim','casefold'):
                    ref = _transform(ref,op,value)
                if ref == code:
                    hits.add(key)
                    path.append(dict(rule=label, original=raw, normalized=code, target=key))
    compare(None,None,'exact')
    for rule in sorted(rules,key=lambda r:text(r.get('rule_id'))):
        if strict or any(rule[k]!=row[k] for k in ('shop_id','source_account','source_id')):
            continue
        if level < (2 if rule['op']=='mapping' else 1):
            continue
        if (instant(rule['known_at'])<=instant(as_of) and
                instant(rule['valid_from'])<=instant(row['at'])<instant(rule['valid_to'])):
            tried.append(rule['rule_id'])
            compare(rule['op'],rule['value'],rule['rule_id'])
    if declared is not None:
        hits.add(declared)
    target = next(iter(hits)) if len(hits)==1 and hits<=targets.keys() else None
    return dict(original=codes[0], target=target, candidates=sorted(hits), rules=tried, path=path)


def _lot_error(header, lines):
    if not lines or header.get('net_vnd') is None or any(x.get('amount_vnd') is None for x in lines):
        return 'missing_detail'
    fees = set()
    for row in lines:
        if row.get('provider') != header.get('provider'):
            return 'line_conflict'
        if row.get('expected_vnd') is not None and row['amount_vnd']!=row['expected_vnd']:
            return 'line_conflict'
        if row['line_type'].endswith('_fee'):
            identity = row['line_type'],row.get('charge_id')
            if identity in fees:
                return 'duplicate_fee'
            fees.add(identity)
    credit = sum(max(0,x['amount_vnd']) for x in lines)
    debit = sum(max(0,-x['amount_vnd']) for x in lines)
    if (credit-debit != header['net_vnd'] or header.get('gross_credit_vnd') not in (None,credit)
            or header.get('gross_debit_vnd') not in (None,debit)):
        return 'lot_total'
    return None


def _parts(bank, targets, hits, level):
    parts = bank['parts']
    if (level<3 or not bank.get('allocation_ref') or bank.get('kind')=='compensation'
            or bank.get('reversal_of') or len(parts)<2):
        return {}
    amounts = {text(p.get('settlement_id')):money(p.get('amount_vnd')) for p in parts}
    if (len(amounts)!=len(parts) or not amounts.keys()<=targets.keys()
            or sum(amounts.values())!=bank['amount_vnd']
            or any(v*bank['amount_vnd']<=0 for v in amounts.values())
            or bank.get('reference') or bank.get('alternate_reference') or hits):
        return {}
    return amounts


def _allocate(headers, banks, as_of, rules, level):
    linked, problems, tried, related = (defaultdict(list) for _ in range(4))
    unallocated, trace, spent, reversed_vnd = [], {}, {}, defaultdict(int)
    reused = {k:Counter(b.get(k) for b in banks if b.get(k)) for k in ('transaction_id','allocation_ref')}
    for b in sorted(banks,key=lambda x:(instant(x['at']),bool(x.get('reversal_of')),x['row_id'])):
        bid, amount = b['row_id'], b.get('amount_vnd')
        targets = {k:h.get('reference') for k,h in headers.items() if h['origin_period']==b['origin_period']
                   and instant(h['at'])<=instant(b['at'])}
        result = trace[bid] = resolve_reference(b,targets,as_of,rules,level=level)
        hits = set(result['candidates'])
        sid = result['target']
        allocations = {}
        reason = 'no_reference_match'
        if 'reference' not in b or amount is None:
            reason, hits = 'missing_column',set(targets)
        elif any(counts[b.get(k)]>1 for k,counts in reused.items()):
            hits.update(p['settlement_id'] for p in b.get('parts',()) if p.get('settlement_id') in targets)
            reason='reused_bank_proof'
        elif b.get('parts') is not None:
            allocations = _parts(b,targets,hits,level)
            hits.update(p.get('settlement_id') for p in b['parts'] if p.get('settlement_id') in targets)
            reason = 'allocation_conflict'
            result['rules'].append('documented_allocation')
        elif sid:
            net = headers[sid].get('net_vnd')
            rev = b.get('reversal_of')
            if b.get('related_id') and b['related_id']!=sid:
                reason='conflicting_references'
            elif net is None:
                reason='missing_column'
            elif rev:
                original = spent.get((rev,sid))
                if (original and original*amount<0 and reversed_vnd[rev,sid]+abs(amount)<=abs(original)):
                    allocations[sid]=amount
                    reversed_vnd[rev,sid]+=abs(amount)
                reason='invalid_reversal'
            elif amount==0 or amount*net>0:
                allocations[sid]=amount
            else:
                reason='unproven_direction'
        elif hits:
            reason='ambiguous_reference'
        if b.get('related_id') in targets:
            key=b['related_id']
            if allocations and set(allocations)!={key}:
                allocations={}
                hits.add(key)
                reason='conflicting_references'
            elif not allocations:
                if not hits and reason=='no_reference_match':
                    related[key].append(b)
                else:
                    hits.add(key)
        if allocations:
            for key,value in allocations.items():
                linked[key].append((b,value))
                if not b.get('reversal_of'):
                    spent[bid,key]=value
        else:
            unallocated.append(dict(row_id=bid,amount_vnd=amount,reason=reason))
            for key in hits:
                problems[key].append(dict(row_id=bid,reason=reason,candidates=sorted(hits)))
        for key in hits | allocations.keys():
            tried[key].extend(result['rules'])
    return linked,problems,tried,related,unallocated,trace


def _route(error, alternatives, complete, due, now, gap):
    if error in ('lot_total','line_conflict','duplicate_fee'):
        return 'investigate',error
    conflicts=[p for p in alternatives if p['reason']!='missing_column']
    if conflicts:
        return 'investigate',conflicts[0]['reason']
    if error or alternatives or not due:
        return 'missing_source',error or ('missing_column' if alternatives else 'missing_due')
    if now<instant(due) and (gap or not complete):
        return 'wait','within_term'
    if not complete:
        return 'missing_source','coverage_gap'
    if gap:
        return 'investigate','short' if gap>0 else 'excess'
    return 'matched','balanced'


def _ref(row, **extra):
    return dict(source_id=row['source_id'],row_id=row['row_id'],revision=row['revision'],**extra)


def reconcile(shop_id, source_account, rows, coverage, as_of, *, rules=(), level=3):
    now = instant(as_of)
    coverage=list(coverage)
    starts={c['source_id']:instant(c['start']) for c in coverage if c.get('start')}
    covered = _coverage(coverage,now)
    rules = sorted(rules,key=lambda r:text(r.get('rule_id')))
    if len({r['rule_id'] for r in rules})!=len(rules):
        raise ValueError('Ambiguous active rule versions')
    facts = {}
    for row in rows:
        validate(row,text(shop_id),text(source_account))
        if instant(row['at'])>now:
            continue
        key = row['source_id'],row['row_id']
        if facts.setdefault(key,row)!=row:
            raise ValueError('Conflicting observation, resolve version before reconciliation')
    headers,details,banks = {},defaultdict(list),[]
    for (source,key), row in sorted(facts.items()):
        if source==SOURCES[0]:
            headers[key]=row
        elif source==SOURCES[1]:
            details[row['settlement_id']].append(row)
        else:
            banks.append(row)
    if any(k not in headers or row['origin_period']!=headers[k]['origin_period']
           for k,lines in details.items() for row in lines):
        raise ValueError('Unscoped settlement line')
    if any('reference' not in b or b.get('amount_vnd') is None for b in banks):
        next(c for c in covered if c['source_id']==SOURCES[2])['complete']=False
    linked,issues,tried,related,unallocated,trace = _allocate(headers,banks,as_of,rules,level)
    components=defaultdict(list)
    for key,lines in details.items():
        for item in lines:
            kind=item['line_type']
            if item.get('charge_id') and (kind=='sale' or kind.endswith('_fee')):
                components[item.get('provider'),kind,item['charge_id']].append(key)
    repeated={sid:('duplicate_fee' if kind.endswith('_fee') else 'line_conflict')
              for (_,kind,_),owners in components.items() if len(owners)>1 for sid in owners}
    packets=[]
    for sid, h in headers.items():
        due = h.get('due_at')
        cutoff = min(instant(due),now) if due else now
        if due and instant(due)<instant(h['at']):
            raise ValueError('Due precedes obligation')
        last = max([cutoff]+[instant(b['at']) for b,_ in linked[sid]]+
                   [instant(b['at']) for b in related[sid]])
        packet_coverage=[dict(c,complete=False) if c['source_id'] in starts and
                         starts[c['source_id']]>instant(h['at']) else c for c in covered]
        ready = {c['source_id']:c['complete'] and instant(c['through'])>=(
            last if c['source_id']==SOURCES[2] else cutoff) for c in packet_coverage}
        complete = all(ready.values())
        error = repeated.get(sid) or _lot_error(h,details[sid])
        expected = h.get('net_vnd')
        applied = sum(v for _,v in linked[sid])
        received = applied + sum(b['amount_vnd'] for b in related[sid])
        if not ready[SOURCES[2]] and not (linked[sid] or related[sid]):
            received = applied = None
        gap = expected-applied if expected is not None and applied is not None else None
        status,reason = _route(error,issues[sid],complete,due,now,gap)
        if related[sid] and status=='matched':
            status,reason='investigate','unallocated'
        refs = [_ref(h),*map(_ref,details[sid])]
        refs.extend(_ref(b,allocated_vnd=v) for b,v in linked[sid])
        refs.extend(_ref(b) for b in related[sid])
        refs.extend(_ref(facts[SOURCES[2],a['row_id']]) for a in issues[sid])
        proof = [facts[e['source_id'],e['row_id']] for e in refs]
        packets.append(dict(schema_version=1, key=dict(shop_id=shop_id,source_account=source_account,
            object_type='batch',business_id=sid,origin_period=h['origin_period']),revision=1,
            evidence_digest=digest([proof,packet_coverage,starts,issues[sid],[r for r in rules if r['rule_id'] in tried[sid]],[trace[x['row_id']] for x in proof
                                                              if x['source_id']==SOURCES[2]]]),
            as_of=as_of,due_at=due,next_check_at=due if status=='wait' else None,coverage=packet_coverage,
            currency='VND',expected_vnd=expected,received_vnd=received,allocated_vnd=applied,open_vnd=gap,
            disposition=status,reason=reason,evidence=refs,rules_tried=sorted(set(['exact',*tried[sid]])),
            alternatives=issues[sid]))
    return dict(packets=packets,unallocated=unallocated,trace=trace)


def from_snapshot(snapshot, source_account, scope, dues):
    """Select by trusted (source,row) -> (account alias, original period), never by amount."""
    rows,coverage=[],[]
    zone=ZoneInfo(snapshot.timezone)
    starts={r.key:r.get('paid_out_at') for r in snapshot.records(SOURCES[0])}
    for name in SOURCES:
        cov=snapshot.coverage.get(name)
        window=cov.usable_window if cov else None
        through=datetime.combine(window.end,time(23,59,59),zone).isoformat() if window else None
        start=datetime.combine(window.start,time.min,zone).isoformat() if window else None
        coverage.append(dict(source_id=name,start=start,through=through,complete=bool(window and
            cov.attested_complete and cov.status.value=='complete' and not cov.rows_quarantined)))
        for r in snapshot.records(name):
            if r.merchant_id!=snapshot.merchant_id or (name,r.key) not in scope:
                raise ValueError('Missing trusted source scope')
            account,period=scope[name,r.key]
            if account!=source_account:
                continue
            common=dict(shop_id=snapshot.merchant_id,source_account=account,origin_period=period,
                        source_id=name,row_id=r.key,revision=r.revision,currency='VND')
            if name==SOURCES[0]:
                fields=dict(at=starts[r.key],reference=r.get('bank_reference'),provider=r.get('provider_code'),
                    net_vnd=r.get('net_vnd'),gross_credit_vnd=r.get('gross_credit_vnd'),
                    gross_debit_vnd=r.get('gross_debit_vnd'),due_at=dues.get(r.key))
            elif name==SOURCES[1]:
                sid=r.get('settlement_id')
                fields=dict(at=starts.get(sid),provider=r.get('provider_code'),settlement_id=sid,
                    amount_vnd=r.get('amount_vnd'),line_type=r.get('line_type'),charge_id=r.get('provider_txn_id'))
            else:
                fields=dict(at=r.get('transaction_at'),reference=r.get('end_to_end_id'),
                            transaction_id=r.get('bank_ref'),amount_vnd=r.get('amount_vnd'))
            if not fields['at']:
                raise ValueError('Missing transaction instant')
            rows.append(to_plain(dict(common,**fields)))
    return rows,coverage
