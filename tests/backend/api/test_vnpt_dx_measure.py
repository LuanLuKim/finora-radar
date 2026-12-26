"""Deterministic, public synthetic v1 episodes. No holdout or provider access under pytest."""
from base64 import b64encode
from collections import Counter
import json
import os
from time import perf_counter
from unittest.mock import patch

from test_vnpt_discrepancy_api import doc
from test_vnpt_published import AT, DUE, KEY, MID, context, packet, process, supplement
from backend.governance.identity import Principal
from backend.investigation.discrepancy_next import next_sources
from backend.orchestrator import discrepancies as dx, discrepancy_text
from backend.shared_state.zones import InMemoryZoneStore

ORDER = ['BOOKS', 'BANK', 'REFUND_LEDGER', 'PARTNER_ADJUSTMENTS', 'COD_STATEMENT']
# Illustrative prior source availability counts, independent of the sample.
STATS = {'BANK': (16, 20), 'PARTNER_ADJUSTMENTS': (3, 20), 'REFUND_LEDGER': (17, 20)}
GROUPS = ('none', 'before_complaint', 'after_complaint')
MODES = ('fixed', 'cheapest', 'value', 'stats')


def generate(group):
    for i, (target, cause, kind, line) in enumerate([
        ('BOOKS','MISSING_ENTRY','BOOKS','missing_entry'),
        ('BANK','REFUND','BANK','refund'),
        ('REFUND_LEDGER','REFUND','REFUND_LEDGER','refund'),
        ('PARTNER_ADJUSTMENTS','ADJUSTMENT','PARTNER_STATEMENT','adjustment'),
        ('COD_STATEMENT','COD_NOT_REMITTED','PARTNER_STATEMENT','cod_pending'),
        ('PARTNER_ADJUSTMENTS','NOT_DUE','PARTNER_STATEMENT','not_due'),
        ('PARTNER_ADJUSTMENTS','FEE',None,None),
    ]):
        balance = 1901 + i * 17
        key = dict(KEY, business_id=f'batch-{i}')
        p = packet(key=key, expected_vnd=598000 + balance, open_vnd=balance)
        evidence = doc(f'ord,L,{line},-{balance},completed,{AT}', kind=kind) if kind else dict(
            supplement(), amount_vnd=balance)
        words = 'Đề nghị kiểm tra khoản hoàn tiền trên bảng kê.' if i == 2 else None
        yield (p, group, words, {target:evidence}), (cause, balance)


@patch.object(dx, '_now', new=lambda: '2026-12-25T12:00:00+07:00')
def run_episode(inputs, mode):
    p, group, words, sources = inputs
    store, state = InMemoryZoneStore(), context()
    author, reviewer = [Principal(k, k, {MID:'accountant'}) for k in ('maker','checker')]
    start = perf_counter()
    row = process(store, p, state, order_ids=['ord'])
    cid = row['case_id']
    def read():
        return dx.case_file(store, state, cid)
    def send(op, data, actor=author):
        view = read()
        body = dict(data, expected_version=view['version'], release_id='rel', request_id=f"review-id-{view['version']}")
        return op(store, state, actor, cid, body)
    metrics = Counter()
    if group != 'none' or words:
        # Time of the inbound letter relative to the fixed detection clock DUE.
        letter = dict(doc(key='letter', kind='NOTE' if group == 'none' else 'CUSTOMER'),
                      issued_at=AT if group == 'after_complaint' else '2026-12-25T11:00:00+07:00',
                      data=b64encode((words or 'Xin kiểm tra.').encode()).decode())
        send(dx.add_document, letter)
        if words and mode == 'gemma':
            report = discrepancy_text.read_new(store, state, cid, call_cap=1)
            metrics.update({k:report[k] for k in ('calls','errors','invalid','insufficient','elapsed_ms')})
            metrics['quotes'] += len(report['readings'])
            metrics['correct_topic'] += sum(r['topic'] == 'refund' for r in report['readings'])
            metrics['extra_drafts'] += len(report['readings'])
            metrics['fallbacks'] += int(not report['readings'])
            metrics['tokens_known'] += report['tokens'] or 0
        # A separate person verifies the letter adds no monetary evidence.
        send(dx.resolve, dict(event_digest=read()['events'][-1]['digest'], note='Cần chứng từ gốc'), reviewer)
        metrics['human_reviews'] += 1
    seen = []
    while True:
        current = read()
        choice = next_sources(dict(current['result'], seen=seen), {}, budget=6-metrics['cost'],
                              strategy=mode if mode in MODES[:3] else 'value', order=ORDER,
                              reliability=STATS if mode in ('stats','gemma') else None)
        if not choice['next']:
            break
        source = choice['next']['evidence_id']
        assert source not in seen
        seen.append(source)
        metrics['cost'] += choice['next']['cost_units']
        metrics['questions'] += int(bool(choice['question']))
        evidence = sources.get(source)
        if not evidence:
            continue
        if 'contract_id' in evidence:
            process(store, dict(p, revision=2, evidence_digest='supplement'), state,
                    order_ids=['ord'], additional_fee=evidence)
        else:
            send(dx.add_document, evidence)
    result = current['result']
    metrics['handed_off'] += int(current['work']['group'] == 'accounting')
    metrics['overdue'] += int(current['work']['overdue'])
    metrics['missed'] += int(not cid)
    if result['status'] == 'EXPLAINED':
        send(dx.decide, dict(decision='approve', version_no=current['version_no'], note='Đã kiểm tra'), reviewer)
        if current['scope']['additional_fee']:
            process(store, dict(p, revision=3, evidence_digest='withdrawn'), state, order_ids=['ord'])
            latest = read()
            metrics['reopened'] += int(latest['status'] == 'REOPENED' and
                                       latest['result']['unexplained_vnd'] == p['open_vnd'])
    metrics['redecisions'] += max(0, len(read()['decisions']) - 1)
    metrics['duration_ms'] = round((perf_counter() - start)*1000, 2)
    return result, choice['stop_reason'], seen, metrics


def score(result, stop, truth):
    cause, amount = truth
    exact = (result['unexplained_vnd'] == 0 and result['explained_vnd'] == amount and
             [(row['cause'], row['amount_vnd']) for row in result['by_cause']] == [(cause, amount)])
    return dict(exact=int(exact), partial=int(not exact and bool(result['by_cause'])),
                wrong_stop=int(not exact and stop == 'ENOUGH_EVIDENCE'), unresolved=int(bool(result['unexplained_vnd'])))


def measure(mode, group):
    rows = []
    totals = Counter()
    for inputs, truth in generate(group):
        result, stop, seen, counts = run_episode(inputs, mode)
        counts.update(score(result, stop, truth))
        totals.update(counts)
        rows.append(dict(key=inputs[0]['key'], sources=seen, stop=stop, metrics=dict(counts)))
    return dict(totals=dict(totals), episodes=rows)


def test_same_inputs_cost_and_coverage(monkeypatch):
    monkeypatch.setenv('FINORA_AI_MODE','off')
    for group in GROUPS:
        for mode in MODES:
            summary = measure(mode, group)['totals']
            assert summary['handed_off'] == 7 and summary['wrong_stop'] == 0
            assert summary['exact'] + summary['unresolved'] == 7
            assert summary['exact'] >= 5 and summary['reopened'] == 1


if __name__ == '__main__':
    modes = MODES + (('gemma',) if os.getenv('FINORA_AI_MODE') == 'live' else ())
    print(json.dumps({g:{m:measure(m,g) for m in modes} for g in GROUPS}, ensure_ascii=False, indent=2))
