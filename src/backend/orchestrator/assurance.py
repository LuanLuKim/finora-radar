"""Finora Radar: one merchant's cash-flow assurance over the active release, and its simulated rule changes.

Everything written here is a simulation record in Z8. No rule, ledger, case status or release is changed.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path

from backend.common.canonical import digest
from backend.financial_intelligence import change_impact, rule_probe, scenarios
from backend.financial_intelligence.assurance import build_cashflow, build_residual
from backend.investigation import evidence_graph, sufficiency, vnpt_hypotheses
from backend.investigation.evidence_planner import Document, narrow, rank_next
from backend.shared_state.errors import VersionConflict

AUTHOR, ZONE = 'orchestrator', 'Z8'
HEAD, DRAFT, RUN, CASE, REQUEST = ('assurance_head', 'assurance_draft', 'assurance_run', 'assurance_case', 'assurance_request')
PLAN_BUDGET = 8
MANIFEST = 'data/_manifest.json'
_KINDS = {'pending': 'Tiền còn trong hạn', 'outstanding': 'Đối tác còn phải trả', 'unverified': 'Chưa đủ bằng chứng'}


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line]


def load_context(dataset: Path, merchant_id: str) -> dict:
    """Read the context built with this package. Another package's context is refused, not adapted."""
    folder = Path(dataset).parent / 'context'
    try:
        meta = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
        actual = sha256((Path(dataset) / MANIFEST).read_bytes()).hexdigest()
        if meta['package_digest'] != actual:
            raise VersionConflict('context belongs to another package')
        rows = {name: [row for row in _jsonl(folder / f'{name}.jsonl') if row['merchant_id'] == merchant_id]
                for name in ('reference_events', 'policy_versions', 'evidence_catalog', 'stores')}
    except (OSError, KeyError, ValueError) as exc:
        raise VersionConflict('assurance context is not available') from exc
    return dict(rows, meta=meta)


def _fields(ctx, collection: str) -> list[dict]:
    return [row.fields for row in ctx.snapshot.records(collection)]


def _settlements(ctx) -> list[dict]:
    lines = defaultdict(list)
    for row in ctx.snapshot.records('settlement_lines'):
        lines[row.get('settlement_id')].append(row.key)
    return [dict(row, line_ids=lines[row['settlement_id']]) for row in _fields(ctx, 'settlements')]


def cashflow(ctx, release, overlay: dict) -> dict:
    meta = overlay['meta']
    start, end = meta['period_start'], meta['period_end']
    orders = [row['order_id'] for row in _fields(ctx, 'sales_orders') if start <= row['order_time'].date().isoformat() <= end]
    out = build_cashflow(release, order_ids=orders, refunds=_fields(ctx, 'refunds'), settlements=_settlements(ctx), as_of=ctx.as_of)
    stores = {row['order_id']: row['store_id'] for row in overlay['stores']}
    for row in out['breakdown']:
        row.update(store_id=stores.get(row['order_id']), incident_id=_incident_id(ctx.merchant_id, row))
    return dict(out, currency='VND', period_start=start, period_end=end, as_of=release.as_of, release_id=release.release_id,
                merchant_id=ctx.merchant_id, orders=len(orders), stores=sorted(set(stores.values())))


def _incident_id(mid: str, row: dict) -> str | None:
    if row['bucket'] not in _KINDS:
        return None
    return 'INC-' + digest([mid, row['bucket'], row['batch_id'] or row['order_id'], row['reason']])[:12]


def _incidents(flow: dict, release, overlay: dict) -> list[dict]:
    groups = defaultdict(list)
    for row in flow['breakdown']:
        if row['incident_id']:
            groups[row['incident_id']].append(row)
    due = {o.order_id: o.expected.due_with_grace for o in release.orders}
    out = []
    for key, rows in groups.items():
        amounts = [row['amount_vnd'] for row in rows]
        batch = rows[0]['batch_id']
        documents = [d for d in overlay['evidence_catalog'] if batch and d['batch_id'] == batch and not d['restricted']]
        dates = [due[r['order_id']] for r in rows if due.get(r['order_id'])]
        out.append(dict(incident_id=key, bucket=rows[0]['bucket'], title=_KINDS[rows[0]['bucket']], reason=rows[0]['reason'],
                        amount_vnd=None if None in amounts else sum(amounts), order_ids=sorted({r['order_id'] for r in rows}),
                        store_ids=sorted({r['store_id'] for r in rows if r['store_id']}), batch_id=batch,
                        due_with_grace=min(dates).isoformat() if dates else None,
                        evidence_ids=sorted({e for r in rows for e in r['evidence_ids']}),
                        missing_evidence=[dict(evidence_id=d['evidence_id'], title=d['title']) for d in documents if d['mandatory']]))
    order = {'unverified': 0, 'outstanding': 1, 'pending': 2}
    return sorted(out, key=lambda i: (order[i['bucket']], -(i['amount_vnd'] or 0), i['incident_id']))


def prepare(ctx, release, dataset: Path) -> dict:
    overlay = load_context(dataset, ctx.merchant_id)
    flow = cashflow(ctx, release, overlay)
    return dict(ctx=ctx, release=release, overlay=overlay, flow=flow, incidents=_incidents(flow, release, overlay))


def _version(store, mid: str) -> int:
    entry = store.get_entry(ZONE, HEAD, mid, 'current')
    return entry['version'] if entry else 0


def overview(store, state: dict) -> dict:
    ctx, release, mid = state['ctx'], state['release'], state['ctx'].merchant_id
    residual = build_residual(release, [o.order_id for o in release.orders])
    return dict(merchant_id=mid, release_id=release.release_id, version=_version(store, mid), currency='VND',
                source_mode=state['overlay']['meta']['source_mode'], cashflow=state['flow'], incidents=state['incidents'],
                residual={k: residual[k] for k in ('receivable_vnd', 'pending_vnd', 'customer_payable_vnd', 'is_settled')},
                notices=[dict(sample_id=row['sample_id'], recorded_at=row['recorded_at'])
                         for row in state['overlay']['policy_versions'] if row['kind'] == 'notice'],
                cases=[_case_view(row['payload']) for row in store.list(ZONE, CASE, mid)],
                runs=[dict(run_id=row['key'], verdict=row['payload']['report']['verdict'], created_at=row['payload']['created_at'],
                           is_current=row['payload']['release_id'] == release.release_id)
                      for row in store.list(ZONE, RUN, mid)],
                decision_scope='SIMULATION_ONLY')


# ------------------------------------------------------------------------------------------------ evidence and scenarios
# collection -> time the record became known, name of the original it was copied from, fields the checks read
_EVIDENCE = {
    'sales_orders': ('order_time', None, ('order_id', 'customer_payable_vnd')),
    'payments': ('completed_at', 'provider_txn_id', ('order_id', 'provider_txn_id', 'provider_code', 'method_code', 'status',
                                                    'amount_vnd', 'completed_at')),
    'settlements': ('paid_out_at', None, ('settlement_id', 'status', 'net_vnd', 'bank_reference', 'bank_account_no', 'settlement_date')),
    'settlement_lines': (None, None, ('settlement_id', 'provider_txn_id', 'line_type', 'amount_vnd')),
    'bank_statement': ('transaction_at', 'bank_ref', ('end_to_end_id', 'account_no', 'amount_vnd')),
    'refunds': ('completed_at', 'provider_refund_id', ('order_id', 'provider_refund_id', 'status', 'amount_vnd')),
}
ORDER_LIMIT = 20


def evidence_rows(ctx, release) -> list[evidence_graph.Row]:
    """Source records, contract terms and open obligations of one merchant in the form the evidence checks read."""
    mid, zone, out = ctx.merchant_id, ctx.as_of.tzinfo, []
    for name, (known, origin, wanted) in _EVIDENCE.items():
        for row in ctx.snapshot.records(name):
            seen = row.get(known) if known else None
            source = row.get(origin) if origin else None
            out.append(evidence_graph.Row(mid, name, row.key, {k: row.get(k) for k in wanted}, f'{name}:{source or row.key}',
                                          seen.astimezone(zone).isoformat() if seen else None))
    for term in ctx.policy.visible_contracts():
        out.append(evidence_graph.Row(mid, 'contracts', term.contract_id, dict(
            method_code=term.method_code, provider_code=term.provider_code, percent_bps=term.percent_bps,
            fixed_fee_vnd=term.fixed_fee_vnd, effective_from=term.effective_from.isoformat(),
            min_vnd=term.min_vnd, max_vnd=term.max_vnd, rail_code=term.rail_code, supersedes=term.supersedes,
            received_at=term.received_at,
            effective_to=term.effective_to.isoformat() if term.effective_to else None, commission_bps=term.commission_bps,
            payment_fee_bps=term.payment_fee_bps, withholding_bps=term.withholding_bps), f'contracts:{term.contract_id}',
            datetime.fromisoformat(term.received_at).astimezone(zone).isoformat() if term.received_at else None))
    residual = build_residual(release, [o.order_id for o in release.orders])
    still_open = {(o['obligation_id'], oid) for o in residual['obligations'] for oid in o['order_ids']}
    still_open |= {(b['code'], oid) for b in residual['batch_reviews'] for oid in b['order_ids']}
    still_open |= {('STATUS_UNKNOWN', oid) for oid in residual['unknown_order_ids']}
    return out + [evidence_graph.Row(mid, 'obligations', f'{key}@{oid}', dict(order_id=oid), f'obligations:{key}')
                  for key, oid in sorted(still_open)]


def _evidence(state: dict) -> tuple:
    ctx = state['ctx']
    rows, graph = evidence_rows(ctx, state['release']), evidence_graph.Graph()
    index = evidence_graph.build(rows, ctx.as_of.isoformat())
    return rows, index, graph, sufficiency.assess_all(index, graph)


def evidence(state: dict) -> dict:
    """How many orders have complete evidence, claim by claim."""
    _, index, _, results = _evidence(state)
    counts = {claim: dict.fromkeys(sufficiency.STATUSES, 0) for claim in sufficiency.CLAIMS}
    for (_, _, claim), result in results.items():
        counts[claim][result['status']] += 1
    credit = next((r.id for r in index.rows.values() if r.kind == 'bank_statement'), None)
    return dict(release_id=state['release'].release_id, as_of=index.as_of, orders=len(index.orders()), claims=counts,
                ready=counts[sufficiency.READY], sample_credit_id=credit, mode='READ_ONLY')


def incident_evidence(state: dict, incident_id: str) -> dict:
    incident, (_, _, graph, results), mid = _incident(state, incident_id), _evidence(state), state['ctx'].merchant_id
    shown = incident['order_ids'][:ORDER_LIMIT]
    return dict(incident_id=incident_id, release_id=state['release'].release_id, mode='READ_ONLY', orders_total=len(incident['order_ids']),
                orders=[dict(order_id=oid, claims={c: results[mid, oid, c] for c in sufficiency.CLAIMS},
                             why=graph.why((mid, oid, sufficiency.READY))) for oid in shown])


def withdraw(state: dict, row_id: str) -> dict:
    """What would change if one record were withdrawn. The records themselves stay as they are."""
    rows, index, graph, results = _evidence(state)
    if not any(r.id == row_id and r.kind != 'obligations' for r in index.rows.values()):
        raise KeyError('unknown record')
    after = evidence_graph.build([r for r in rows if r.id != row_id], index.as_of)
    out = sufficiency.reassess(index, after, graph, results)
    status = lambda found, key: found[key]['status'] if key in found else None
    return dict(row_id=row_id, mode='SIMULATION', release_id=state['release'].release_id,
                changed=[dict(order_id=key[1], claim_id=key[2], before=status(results, key), after=status(out['results'], key))
                         for key in out['changed'] if status(results, key) != status(out['results'], key)],
                equals_full_scan=out['results'] == sufficiency.assess_all(after, evidence_graph.Graph()),
                **{k: out[k] for k in ('orders_reassessed', 'orders_total', 'rows_read', 'full_rows_read')})


def scenario(state: dict, partner_id: str, rail: str, start: date, *, percent_bps=None, due_days=None) -> dict:
    """The report's own orders under changed terms. Orders without a capture or a known fee are left out and counted."""
    ctx, release, flow = state['ctx'], state['release'], state['flow']
    running = [scenarios.Terms(t.contract_id, t.provider_code, t.method_code, t.effective_from, t.effective_to, t.percent_bps,
                               t.sla_business_days, t.cutoff_hour, t.fixed_fee_vnd, t.min_vnd, t.max_vnd,
                               contract_id=t.contract_id, rail_code=t.rail_code, received_at=t.received_at,
                               supersedes=t.supersedes)
               for t in ctx.policy.visible_contracts()
               if not (t.commission_bps or t.payment_fee_bps or t.withholding_bps)]
    paid = {}
    for row in _fields(ctx, 'payments'):
        if row['status'] == 'success' and row.get('completed_at') and (
                row['order_id'] not in paid or row['completed_at'] < paid[row['order_id']]['completed_at']):
            paid[row['order_id']] = row
    refunds, banked = defaultdict(int), defaultdict(int)
    for row in flow['breakdown']:
        if row['bucket'] in ('refund', 'received'):
            (refunds if row['bucket'] == 'refund' else banked)[row['order_id']] += row['amount_vnd'] or 0
    counted = {row['order_id'] for row in flow['breakdown'] if row['bucket'] == 'fee'}
    sales = [scenarios.Sale(oid, ctx.merchant_id, row['provider_code'], row['method_code'], row['amount_vnd'], row['completed_at'],
                            banked[oid], refunds[oid]) for oid, row in paid.items() if oid in counted]
    trial = scenarios.change_terms(running, partner_id, rail, start, percent_bps=percent_bps, due_days=due_days)
    out = scenarios.compare(sales, running, trial, as_of=ctx.as_of.date(), holidays=ctx.policy.calendar.holidays,
                            release_id=release.release_id)
    return dict(out, orders_left_out=flow['orders'] - len(sales))


# ------------------------------------------------------------------------------------------------ guarded writes
def _guard(body: dict, allowed: set[str], release) -> tuple[str, int]:
    if set(body) - allowed - {'release_id', 'request_id', 'expected_version'}:
        raise ValueError('unexpected fields')
    request, version = body.get('request_id'), body.get('expected_version')
    if not isinstance(request, str) or not 8 <= len(request) <= 80 or type(version) is not int or version < 0:
        raise ValueError('request_id and expected_version are required')
    if body.get('release_id') != release.release_id:
        raise VersionConflict('release changed')
    return request, version


def _repeat(store, mid: str, request: str, fingerprint: str) -> dict | None:
    saved = store.get(ZONE, REQUEST, mid, request)
    if saved and saved['fingerprint'] != fingerprint:
        raise VersionConflict('request_id was used with another input')
    return saved and dict(saved['response'], repeated=True)


def _commit(store, mid: str, principal, release, request: str, version: int, fingerprint: str, kind: str, key: str,
            payload: dict, response: dict, also=()) -> dict:
    with store.transaction(mid):
        if done := _repeat(store, mid, request, fingerprint):
            return done
        store.require_active_release(mid, release.release_id)
        head = store.put(ZONE, HEAD, mid, 'current', dict(kind=kind, key=key), AUTHOR, expected_version=version)
        response = dict(response, version=head['version'])
        store.put(ZONE, kind, mid, key, payload, AUTHOR, expected_version=0, expected_release_id=release.release_id)
        for other, name, body, known in also:
            store.put(ZONE, other, mid, name, body, AUTHOR, expected_version=known)
        store.put(ZONE, REQUEST, mid, request, dict(fingerprint=fingerprint, response=response), AUTHOR, expected_version=0)
        store.audit(mid, principal.account_id, kind, key, dict(release_id=release.release_id, request_id=request,
                                                               input_digest=fingerprint, simulation=True))
    return dict(response, repeated=False)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def recorded_notice(state: dict, sample_id) -> dict:
    notice = next((row for row in state['overlay']['policy_versions']
                   if row['kind'] == 'notice' and row['sample_id'] == sample_id), None)
    if notice is None:
        raise KeyError('unknown notice')
    return notice


def save_draft(store, state: dict, principal, body: dict, reading: dict, parsed: dict) -> dict:
    ctx, release = state['ctx'], state['release']
    request, version = _guard(body, {'sample_id'}, release)
    notice = recorded_notice(state, body.get('sample_id'))
    mark = digest(['draft', body['sample_id'], reading['mode'], parsed])
    key = 'DRF-' + digest([ctx.merchant_id, request, mark])[:16]
    payload = dict(draft_id=key, release_id=release.release_id, sample_id=body['sample_id'], ocr_mode=reading['mode'],
                   provider=reading['provider'], pages=reading['pages'], parsed=parsed, recorded_at=notice['recorded_at'],
                   created_by=principal.account_id, created_at=_now())
    return _commit(store, ctx.merchant_id, principal, release, request, version, mark, DRAFT, key, payload,
                   {k: payload[k] for k in ('draft_id', 'ocr_mode', 'provider', 'pages', 'parsed', 'recorded_at')})


def draft(store, mid: str, draft_id) -> dict:
    row = store.get(ZONE, DRAFT, mid, draft_id) if isinstance(draft_id, str) and draft_id else None
    if row is None:
        raise KeyError('unknown draft')
    return row


def preview(store, state: dict, principal, body: dict, saved: dict, approved, candidate) -> dict:
    """``approved`` is the condition the person confirmed, ``candidate`` the rule being tried."""
    ctx, release, mid = state['ctx'], state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'draft_id', 'confirmed', 'candidate'}, release)
    if saved['release_id'] != release.release_id:
        raise VersionConflict('draft belongs to another release')
    mark = digest(['preview', saved['draft_id'], approved.as_dict(), candidate.as_dict()])
    if done := _repeat(store, mid, request, mark):
        return done
    rows = [change_impact.RefRow.from_dict(row) for row in state['overlay']['reference_events']]
    index = change_impact.build_index(rows, ctx.as_of)
    impact = change_impact.run(index, index, None, candidate, verify=True)
    probe = rule_probe.probe(approved, candidate, rails={r.rail for r in rows}, partners={r.partner_id for r in rows})
    history = rule_probe.backtest(rows, approved, candidate)
    findings = {o.order_id: o.primary_code for o in release.orders}
    residual = build_residual(release, impact['changed_ids'])
    unverified = next((i for i in state['incidents'] if i['bucket'] == 'unverified'), None)
    report = dict(verdict=probe['verdict'], touched_ids=impact['touched_ids'], changed_ids=impact['changed_ids'],
                  changed_without_finding=[oid for oid in impact['changed_ids'] if findings.get(oid) == 'NONE'],
                  before=impact['before'], after=impact['after'],
                  work={k: impact[k] for k in ('rows_read', 'rows_indexed', 'orders_total', 'fallback', 'fallback_reason', 'full_scan_rows_read',
                                               'full_scan_equal')},
                  residual=residual, history=history, counterexample=probe,
                  evidence_plan=plan(state, unverified['incident_id'], ()) if unverified else None,
                  approved_rule=approved.as_dict(), candidate_rule=candidate.as_dict(), limits=[
                      'Kết quả mô phỏng. Báo cáo gốc và luật đang dùng không thay đổi.',
                      'Không tìm thấy lỗi trong số ca đã thử không chứng minh luật đúng.'])
    key = 'RUN-' + digest([mid, request, mark])[:16]
    payload = dict(run_id=key, release_id=release.release_id, draft_id=saved['draft_id'], ocr_mode=saved['ocr_mode'],
                   input_versions=dict(snapshot_digest=release.input_versions.get('snapshot_digest'),
                                       package_digest=state['overlay']['meta']['package_digest']),
                   report=report, created_by=principal.account_id, created_at=_now())
    return _commit(store, mid, principal, release, request, version, mark, RUN, key, payload,
                   dict(report, run_id=key, release_id=release.release_id, ocr_mode=saved['ocr_mode']))


def run(store, mid: str, run_id: str, release) -> dict:
    row = store.get(ZONE, RUN, mid, run_id)
    if row is None:
        raise KeyError('unknown run')
    return dict(row, is_current=row['release_id'] == release.release_id)


# ------------------------------------------------------------------------------------------------ evidence and cases
def _incident(state: dict, incident_id) -> dict:
    found = next((i for i in state['incidents'] if i['incident_id'] == incident_id), None)
    if found is None:
        raise KeyError('unknown incident')
    return found


def _documents(state: dict, incident: dict) -> list[dict]:
    return [d for d in state['overlay']['evidence_catalog'] if incident['batch_id'] and d['batch_id'] == incident['batch_id']]


def plan(state: dict, incident_id: str, seen, *, llm=None, use_model: bool = False) -> dict:
    """What to read next. Content is returned only for documents already opened."""
    incident = _incident(state, incident_id)
    rows = {d['evidence_id']: d for d in _documents(state, incident)}
    if not rows:
        return dict(incident_id=incident_id, next=None, ranking=[], read=[], open_hypotheses=[], stop_reason='NO_CATALOGUE')
    if len(set(seen)) != len(seen) or any(e not in rows or rows[e]['restricted'] for e in seen):
        raise PermissionError('document outside the permitted scope')
    documents = [Document(d['evidence_id'], d['source_id'], d['cost_units'], d['separates'], d['mandatory'],
                          not d['restricted'], d['title']) for d in rows.values()]
    names = state['overlay']['meta']['hypotheses']
    open_, by_id = sorted(names), {d.evidence_id: d for d in documents}
    for key in seen:
        open_ = narrow(open_, by_id[key], rows[key]['reads_as'])
    left = PLAN_BUDGET - sum(rows[e]['cost_units'] for e in seen)
    read = [dict(evidence_id=e, title=rows[e]['title'], content=rows[e]['content'], origin=rows[e]['origin']) for e in seen]
    out = dict(rank_next(open_, documents, seen, max(0, left)), incident_id=incident_id, read=read,
               open_hypotheses=[dict(id=h, text=names[h]) for h in open_], cost_unit='đơn vị mô phỏng')
    if use_model:
        out['model'] = dict(vnpt_hypotheses.suggest(incident['title'], names, read, llm=llm), names=names)
    return out


def _case_view(row: dict) -> dict:
    return {k: row[k] for k in ('case_id', 'incident_id', 'status', 'title', 'amount_vnd', 'assignee_id', 'created_at', 'release_id')}


def create_case(store, state: dict, principal, body: dict) -> dict:
    ctx, release, mid = state['ctx'], state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'incident_id', 'assignee_id', 'evidence_ids', 'run_id'}, release)
    incident = _incident(state, body.get('incident_id'))
    evidence, assignee = body.get('evidence_ids', []), body.get('assignee_id', principal.account_id)
    if not isinstance(evidence, list) or not all(isinstance(e, str) for e in evidence):
        raise ValueError('evidence_ids must be a list')
    readable = {d['evidence_id'] for d in _documents(state, incident) if not d['restricted']}
    if set(evidence) - set(incident['evidence_ids']) - readable:
        raise ValueError('unknown evidence')
    if assignee != principal.account_id:
        raise PermissionError('a case can only be taken by the signed-in person')
    if body.get('run_id') is not None:
        run(store, mid, body['run_id'], release)
    missing = [d for d in incident['missing_evidence'] if d['evidence_id'] not in evidence]
    mark = digest(['case', incident['incident_id'], sorted(evidence), assignee, body.get('run_id')])
    if done := _repeat(store, mid, request, mark):
        return done
    key = 'ASC-' + digest([mid, release.release_id, incident['incident_id']])[:16]
    if store.get(ZONE, CASE, mid, key):
        raise VersionConflict('this incident already has a case')
    payload = dict(case_id=key, incident_id=incident['incident_id'], release_id=release.release_id, title=incident['title'],
                   status='WAITING_EVIDENCE' if missing or incident['amount_vnd'] is None else 'OPEN',
                   amount_vnd=incident['amount_vnd'], incident=incident, evidence_ids=sorted(evidence), missing_queries=missing,
                   run_id=body.get('run_id'), assignee_id=assignee, created_by=principal.account_id, created_at=_now(),
                   simulation=True)
    return _commit(store, mid, principal, release, request, version, mark, CASE, key, payload,
                   dict(_case_view(payload), missing_queries=missing))


def case(store, state: dict, case_id: str, later=None) -> dict:
    """Read a saved case. ``later`` is a newer observation evaluated apart from the release."""
    mid, release = state['ctx'].merchant_id, state['release']
    row = store.get(ZONE, CASE, mid, case_id)
    if row is None:
        raise KeyError('unknown case')
    out = dict(row, is_current=row['release_id'] == release.release_id, history=[
        dict(action=a['action'], actor=a['actor'], at=a['at']) for a in store.audit_trail(mid, case_id)], review_preview=None)
    if later is None or not out['is_current']:
        return out
    names = ('expected_net_vnd', 'verified_received_vnd', 'pending_vnd', 'outstanding_vnd', 'unverified_vnd')
    flow = cashflow(later.context, later.release, state['overlay'])
    still = {r['incident_id'] for r in flow['breakdown']}
    if row['incident_id'] not in still:
        out['review_preview'] = dict(suggested_status='REVIEW_REQUIRED', simulation=True, release_id=later.release.release_id,
            reason='Có báo Có mới hợp lệ và đã phân bổ tới đơn', original={k: state['flow'][k] for k in names},
            simulated={k: flow[k] for k in names})
    return out
