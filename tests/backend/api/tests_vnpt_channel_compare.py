"""Independent checks. Count multiplicities, do not replace row identities with totals."""
from collections import Counter, defaultdict
from backend.common.canonical import canonical_json, to_plain


def counted(rows):
    return Counter(map(canonical_json, rows))


def compare(a, b):
    assert a.keys()==b.keys()
    assert a['tables'].keys()==b['tables'].keys()
    for name, rows in a['tables'].items():
        left, right = counted(rows), counted(b['tables'][name])
        assert left==right, (name, list((left-right).items())[:1], list((right-left).items())[:1])
    for name in a.keys()-{'tables'}:
        assert a[name]==b[name], name


def result(api, mid):
    ctx, release = api.binding(mid)
    tables = {name:[r.business_payload() for r in rows] for name,rows in ctx.snapshot.collections.items()}
    for name in ('orders','findings','obligations','allocations','links'):
        rows = to_plain(getattr(release, name))
        for row in rows:
            row.pop('version', None)
        tables[name] = rows
    return dict(tables=tables, coverage={k:(v.status, v.usable_window) for k,v in ctx.snapshot.coverage.items()})


def verify(api, mid, truth, at):
    ctx, release = api.binding(mid)
    bank = defaultdict(list)
    for entry in release.allocations:
        if entry.layer=='bank->settlement':
            bank[entry.target.key].append((entry.source.key,entry.amount_vnd))
    actual = {r.key:r.get('net_vnd') for r in ctx.snapshot.records('settlements')}
    assert actual=={p['id']:p['net'] for p in truth if p['visible']<=at}
    missing = []
    for p in truth:
        if p['visible']>at:
            continue
        expected = [(key,amt) for key,amt,ts in p['movements'] if ts<=at]
        assert Counter(bank[p['id']])==Counter(expected), (p,bank[p['id']])
        gap = p['net']-sum(x for _,x in expected)
        if gap and p['due']<=at:
            missing.append((p['id'], gap))
    return missing


def verify_source(api, mid, views, at):
    ctx, release = api.binding(mid)
    for name, entries in views[mid].items():
        visible = [row for version,row in entries if version<=at.timestamp()]
        columns = set().union(*(r.keys() for r in visible))
        expected = [{k:row.get(k) if row.get(k)!='' else None for k in columns} for row in visible]
        actual = [{k:r.get(k) for k in columns} for r in ctx.snapshot.records(name)]
        assert counted(expected)==counted(actual), name


def verify_absence(api,mid,truth,at):
    actual = {f.scope_id:f.exposure_vnd for f in api.binding(mid)[1].findings if f.code=='SETTLEMENT_LATE'}
    expected = {p['order']:p['net'] for p in truth if not p['movements'] and p['net']
                and p['visible']<=at and p['due'].date()<at.date()}
    assert actual==expected
    return len(expected)
