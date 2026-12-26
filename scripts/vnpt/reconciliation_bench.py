"""Paired CPU-only controls. Input and expected allocations are constructed before running either matcher."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from math import ceil
from random import Random
from time import perf_counter_ns, process_time_ns
import tracemalloc

from backend.common.canonical import digest
from backend.data_integration.models import NormalizedDataSnapshot, Record, SourceRef
from backend.financial_intelligence.matching import EngineConfig, build_index
from backend.financial_intelligence.reconciliation import reconcile
from .channel_world import SEEDS

HEADER, LINE, BANK = SOURCES = ('settlements','settlement_lines','bank_statement')
METHODS = ('S01','0','1','2','3')


def controls(seed):
    groups = []
    for shop in ('Shop-N','Shop-S'):
        # Reset per shop deliberately: same amounts, times, IDs and codes across tenants.
        rng = Random(seed)
        account = 'outlet-' + shop[-1]
        day = datetime(2026,11,rng.randint(1,20),10,tzinfo=timezone(timedelta(hours=7)))
        due = day + timedelta(days=2)
        period = str(day.date())
        scope = dict(shop_id=shop,source_account=account)
        rows, answers = [], {}

        def row(source, key, moment, **fields):
            rows.append(dict(scope, source_id=source,row_id=key,revision=1,currency='VND',
                             origin_period=period,at=moment.isoformat(),**fields))

        def lot(code, amount, *, status='matched', no_answer=False):
            sid = 's'+str(rng.getrandbits(48))
            row(HEADER,sid,day,reference=code,net_vnd=amount,due_at=due.isoformat())
            row(LINE,'l'+sid,day,settlement_id=sid,amount_vnd=amount,line_type='sale' if amount>=0 else 'refund')
            answers[sid] = dict(links={},expected=amount,status=status,no_answer=no_answer)
            return sid

        def move(ref, value, allocations, **fields):
            key = 'b'+str(rng.getrandbits(48))
            row(BANK,key,day+timedelta(hours=1),reference=ref,amount_vnd=value,**fields)
            for sid, part in allocations.items():
                answers[sid]['links'][key] = part
            return key

        def sample(now, missing=False):
            rng.shuffle(rows)
            coverage = [dict(source_id=source,through=now.isoformat(),complete=True)
                        for source in SOURCES if not (missing and source==BANK)]
            groups.append(dict(seed=seed,inputs=dict(scope,rows=rows,rules=rules,coverage=coverage,
                                                    as_of=now.isoformat()),truth=answers))

        n = rng.randrange(10000,999999)
        x = n * 5
        y = n * 2
        suffix = str(n)
        canonical = 'WEB-'+suffix
        prefix = 'BR-'+suffix
        external = 'r'+str(rng.getrandbits(32))
        rules = [dict(scope,source_id=BANK,rule_id='policy-'+op,op=op,value=value,
                      known_at=day.isoformat(),valid_from=day.isoformat(),valid_to=due.isoformat())
                 for op,value in [('prefix','BR-'),('mapping',{external:canonical})]]
        for ref, code, value in [(suffix+'a',suffix+'a',x),('S'+suffix,'S'+suffix,-y),
                                 (suffix,prefix,x),(external,canonical,x)]:
            sid = lot(code,value)
            move(ref,value,{sid:value})
        sid = lot('d'+suffix,x)
        move('d'+suffix,y,{sid:y})
        move('d'+suffix,x-y,{sid:x-y})
        sid = lot('j'+suffix,x)
        original = move('j'+suffix,x+y,{sid:x+y})
        move('j'+suffix,-y,{sid:-y},reversal_of=original)
        group = {lot('g'+suffix,x):x,lot('h'+suffix,y):y}
        move(None,x+y,group,allocation_ref='R'+suffix,
             parts=[dict(settlement_id=s,amount_vnd=v) for s,v in group.items()])
        for gap in (-1,1):
            code = str(gap)+suffix
            sid = lot(code,x,status='investigate')
            move(code,x-gap,{sid:x-gap})
        for _ in range(2):
            lot('C'+suffix,x,status='investigate',no_answer=True)
        move('C'+suffix,x,{})
        lot('D'+suffix,x,status='investigate',no_answer=True)
        move(None,x,{})
        lot('BR-f'+suffix,x,status='investigate',no_answer=True)
        move('f'+suffix,x,{},kind='compensation')
        sample(due)
        rows,answers = [],{}
        sid = lot(canonical,x,status='wait')
        move(canonical,y,{sid:y})
        sample(day+timedelta(hours=2))
        rows,answers = [],{}
        lot(prefix,x,status='missing_source')
        sample(due,missing=True)
    return groups


def _s01(shop_id,source_account,rows,as_of,**unused):
    """Convert observable fields. S01 exposes links and totals but no v1 routes."""
    tables = defaultdict(list)
    for row in rows:
        source,key = row['source_id'],row['row_id']
        fields = dict(row)
        if source==HEADER:
            fields.update(bank_reference=row['reference'],bank_account_no=source_account,status='paid')
        elif source==BANK:
            fields.update(end_to_end_id=row['reference'],account_no=source_account,
                          booking_date=datetime.fromisoformat(row['at']).date())
        tables[source].append(Record(source,key,shop_id,fields,SourceRef('sim',source,key,shop_id,'','','1')))
    snapshot = NormalizedDataSnapshot(shop_id,'sim','1',datetime.fromisoformat(as_of).date(),
        'Asia/Ho_Chi_Minh',{k:tuple(v) for k,v in tables.items()},{},{},(),())
    ix = build_index(snapshot,frozenset(),EngineConfig())
    packets = []
    for sid in ix.settlements:
        evidence = [dict(row_id=r.key,allocated_vnd=r.get('amount_vnd'),source_id=BANK)
                    for r in ix.bank_by_settlement.get(sid,())]
        lines, expected, total = ix.settlement_amounts(sid)
        complete = total is not None and lines==expected==total and sid not in ix.ambiguous_settlements
        packets.append(dict(key=dict(business_id=sid), evidence=evidence,
                            disposition='matched' if complete else None, expected_vnd=expected,
                            allocated_vnd=total,open_vnd=expected-total if total is not None else None))
    return dict(packets=packets)


def evaluate(method, inputs):
    return _s01(**inputs) if method=='S01' else reconcile(**inputs,level=int(method))


def score(group, result):
    truth = group['truth']
    facts = {r['row_id']:r['amount_vnd'] for r in group['inputs']['rows'] if r['source_id']==BANK}
    hits = Counter()
    spent = Counter()
    packets = {p['key']['business_id']:p for p in result['packets']}
    if set(packets)!=set(truth) or len(packets)!=len(result['packets']):
        raise AssertionError('Missing, duplicate or unexpected packet')
    for key, target in truth.items():
        pkt = packets[key]
        route = pkt['disposition']
        links = Counter((e['row_id'],e['allocated_vnd']) for e in pkt['evidence']
                        if e['source_id']==BANK and 'allocated_vnd' in e)
        gold = Counter(target['links'].items())
        for (row, amount), count in links.items():
            spent[row] += abs(amount)*count
        hits['wrong_links'] += sum((links-gold).values())
        hits['missing_links'] += sum((gold-links).values())
        hits['no_answer'] += target['no_answer']
        hits['no_answer_attached'] += target['no_answer'] and bool(links)
        should_match = target['status']=='matched'
        hits['matchable'] += should_match
        received = sum(target['links'].values()) if target['status']!='missing_source' else None
        gap = target['expected']-received if received is not None else None
        unavailable = gap is not None and pkt['open_vnd'] is None
        same_money = (pkt['expected_vnd']==target['expected']
                      and pkt['allocated_vnd']==received and pkt['open_vnd']==gap)
        hits['unavailable_money'] += unavailable
        hits['wrong_money'] += not same_money and not unavailable
        if gap is not None and not unavailable:
            hits['absolute_open_error_vnd'] += abs(pkt['open_vnd']-gap)
        correct = links==gold and same_money
        hits['fully_matched_correct'] += route=='matched' and should_match and correct
        hits['wrong_match'] += route=='matched' and not (should_match and correct)
        hits['missed_gap'] += target['status']=='investigate' and (
            route=='matched' or pkt['open_vnd']==0 or route in ('wait','missing_source'))
        hits['missed_match'] += should_match and route!='matched'
        hits['wait_overdue'] += route=='wait' and pkt['due_at']<=group['inputs']['as_of']
        hits['obligations'] += 1
        if route:
            hits[route] += 1
    hits['double_spent'] += sum(value>abs(facts[row]) for row,value in spent.items())
    return hits


def benchmark(groups, measure=True):
    metrics = {}
    for method in METHODS:
        counters, reasons, keys, elapsed = Counter(),Counter(),set(),[]
        cpu = 0
        for group in groups:
            started,clock = perf_counter_ns(),process_time_ns()
            observed = evaluate(method,group['inputs'])
            cpu += process_time_ns()-clock
            elapsed.append(perf_counter_ns()-started)
            counters.update(score(group,observed))
            if method!='S01':
                for packet in observed['packets']:
                    reasons[packet['reason']] += 1
                    if packet['disposition']=='investigate':
                        keys.add((group['seed'],digest(packet['key'])))
        elapsed.sort()
        def percentile(p):
            return round(elapsed[ceil(len(elapsed)*p)-1]/1e6,4)
        peak = None
        if measure:
            tracemalloc.start()
            try:
                for group in groups:
                    evaluate(method,group['inputs'])
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        data = dict(counters,fully_matched_rate=counters['fully_matched_correct']/counters['obligations'],
                    cpu_ms=round(cpu/1e6,4),p50_ms=percentile(.50),p95_ms=percentile(.95),
                    peak_python_bytes=peak, calls=len(groups), reasons=dict(reasons) if reasons else None,
                    investigate_keys=len(keys) if method!='S01' else None)
        for name in ('investigate','wait','wait_overdue','missing_source','review_change'):
            data[name] = counters[name] if method!='S01' else None
        metrics[method] = data
    return metrics


if __name__=='__main__':
    cases = [item for seed in SEEDS for item in controls(seed)]
    print(json.dumps(dict(seeds=SEEDS,fixture_digest=digest(cases),metrics=benchmark(cases),
                          cases=cases),indent=2,ensure_ascii=False))
