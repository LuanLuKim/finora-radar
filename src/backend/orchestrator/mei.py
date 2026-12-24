"""Complaint investigations for one merchant: load, run, keep the history, learn from verified cases only.

Everything written here is a simulation record in Z8. No refund, ledger entry or message leaves the system.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from backend.common.canonical import digest
from backend.investigation import evidence_graph, mei, vnpt_hypotheses
from backend.shared_state.errors import VersionConflict

from .assurance import ZONE, _commit, _guard, _now, _version

RUN, LESSON, NOTE, STEP = 'mei_run', 'mei_lesson', 'mei_feedback', 'mei_lesson_step'
FOLDER = Path(__file__).resolve().parents[3] / 'datasets/vnpt'
MIN_TRIAL, MIN_GAIN = 10, .05        # a saving of one or two units on a few cases is noise, not a lesson


def complaint_of(raw: Mapping) -> mei.Complaint:
    return mei.Complaint(raw['case_id'], raw['merchant_id'], raw['account'], raw['amount_vnd'], raw['partner_id'],
                         tuple(tuple(n) for n in raw['notices']), raw['opened_at'], raw.get('channel', 'VI'))


def index_of(rows: Iterable[Mapping], as_of: str) -> evidence_graph.Index:
    return evidence_graph.build([evidence_graph.Row(r['merchant_id'], r['kind'], r['key'], r['fields'], r['source_id'], r['available_at'],
                                                    r.get('permitted', True), r.get('replaced_by')) for r in rows], as_of)


def learn_case(memory: mei.Memory, case: Mapping, verdict: str) -> None:
    """One verified case: which sources were usable for it, and what the answer was."""
    complaint, index = complaint_of(case['complaint']), index_of(case['rows'], case['complaint']['as_of'])
    everything = mei.investigate(index, complaint, mei.Memory(), read_all=True, budget=99)
    for step in everything['steps']:
        memory.learn(complaint, step['source'], step['status'] == mei.OK)
    memory.confirm(complaint, verdict)


# ------------------------------------------------------------------------------------------------ one merchant's complaints
def _load(name: str) -> list[dict]:
    return json.loads((FOLDER / name).read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def _history() -> tuple[mei.Memory, tuple]:
    """The learned order, and verified cases kept apart to try a lesson on."""
    memory, trial = mei.Memory(), []
    for case in _load('mei-history.json'):
        if case['use'] == 'learn':
            learn_case(memory, case, case['verified'])
        else:
            trial.append(case)
    return memory, tuple(trial)


def _cases(mid: str) -> dict[str, dict]:
    return {c['complaint']['case_id']: c for c in _load('mei-demo.json') if c['complaint']['merchant_id'] == mid}


def _case(mid: str, case_id: str) -> dict:
    found = _cases(mid).get(case_id)
    if found is None:
        raise KeyError('unknown complaint')
    return found


def _runs(store, mid: str, case_id: str | None = None) -> list[dict]:
    rows = sorted((r['payload'] for r in store.list(ZONE, RUN, mid)), key=lambda r: (r['case_id'], r['run']))
    return [r for r in rows if case_id in (None, r['case_id'])]


def _lessons(store, mid: str) -> list[dict]:
    return sorted((dict(r['payload'], stored=r['version']) for r in store.list(ZONE, LESSON, mid)), key=lambda x: x['created_at'])


def _active(lessons: Iterable[dict]) -> tuple[mei.Lesson, ...]:
    return tuple(mei.Lesson(x['lesson_id'], x['partner_id'], x['when'], x['first']) for x in lessons if x['status'] == 'ACTIVE')


def _say(row) -> str:
    """One record in the words a person would read."""
    f = row.fields
    money = f"{f.get('amount_vnd', 0):,}".replace(',', '.') + ' đồng'
    return {'mei_ledger': lambda: f"Bút toán {f['txn_id']}, {money}, {'hoàn tất' if f['status'] == 'completed' else 'đang chờ'}, lúc {f['at'][11:19]}",
            'mei_bank': lambda: f"Ghi nợ {money}, giao dịch {f['txn_id']}, lúc {f['at'][11:19]}",
            'mei_reversals': lambda: f"Hoàn {money} cho giao dịch {f['txn_id']}",
            'mei_allocation': lambda: f"Giao dịch {f['txn_id']} trả cho hóa đơn {f['invoice_id']}, kỳ {f['period']}",
            'mei_invoices': lambda: f"Hóa đơn {f['invoice_id']}, nghĩa vụ {f['obligation_id']}, nhận giao dịch {f['txn_id']}"}[row.kind]()


def _view(run: dict) -> dict:
    return {k: v for k, v in run.items() if k not in ('options',)}


def overview(store, state: dict) -> dict:
    mid, latest = state['ctx'].merchant_id, {}
    for run in _runs(store, mid):
        latest[run['case_id']] = run
    cases = []
    for cid, case in _cases(mid).items():
        c, run = case['complaint'], latest.get(cid)
        times = [datetime.fromisoformat(n[1]) for n in c['notices']]
        cases.append(dict(case_id=cid, title=c['title'], amount_vnd=c['amount_vnd'], partner_id=c['partner_id'], at=c['notices'][0][1],
                          gap_seconds=int((max(times) - min(times)).total_seconds()), can_wait='later' in c,
                          verdict=run and run['result']['verdict'], stop_reason=run and run['stop_reason'], runs=run['run'] if run else 0))
    memory, trial = _history()
    return dict(merchant_id=mid, release_id=state['release'].release_id, version=_version(store, mid), cases=cases, hypotheses=mei.HYPOTHESES,
                sources={k: s.title for k, s in mei.SOURCES.items()}, lessons=[{k: v for k, v in x.items() if k != 'stored'} for x in _lessons(store, mid)],
                learned_from=memory.cases, trial_cases=len(trial), source_mode='synthetic', decision_scope='SIMULATION_ONLY')


def _investigate(case: dict, lessons: tuple, options: dict) -> dict:
    index, graph = index_of(case['rows'], options['as_of']), evidence_graph.Graph()
    out = mei.investigate(index, complaint_of(case['complaint']), _history()[0], lessons=lessons, cross_check=options['cross_check'],
                          limit=options['steps'], graph=graph)
    rows = {r.id: r for r in index.rows.values()}
    for step in out['steps']:
        step['records'] = [dict(id=i, text=_say(rows[i]), available_at=rows[i].available_at) for i in step['row_ids']]
    return out


def investigate(store, state: dict, principal, case_id: str, body: dict) -> dict:
    ctx, release, mid = state['ctx'], state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'steps', 'cross_check', 'later'}, release)
    case = _case(mid, case_id)
    steps, cross, later = body.get('steps'), body.get('cross_check', False), body.get('later', False)
    if (steps is not None and (type(steps) is not int or not 1 <= steps <= len(mei.SOURCES))) or type(cross) is not bool or type(later) is not bool:
        raise ValueError('steps, cross_check and later are not valid')
    if later and 'later' not in case['complaint']:
        raise ValueError('nothing new is expected for this case')
    lessons, before = _lessons(store, mid), _runs(store, mid, case_id)
    # What a case already knows is never forgotten: a newer cut or a second source stays in use for every later run.
    later = later or any(r['options']['as_of'] == case['complaint'].get('later') for r in before)
    cross = cross or any(r['options']['cross_check'] for r in before)
    options = dict(as_of=case['complaint']['later' if later else 'as_of'], steps=steps, cross_check=cross,
                   lessons=[x['lesson_id'] for x in lessons if x['status'] == 'ACTIVE'])
    mark = digest(['mei', case_id, options, len(before)])
    out = _investigate(case, _active(lessons), options)
    also, refutes, suspended = [], None, []
    old = next((r for r in reversed(before) if r['result']['verdict'] and not r['refuted']), None)
    if old and out['stop_reason'] != 'WAITING' and out['result']['verdict'] != old['result']['verdict']:
        # Later evidence overrules an answer already given. The answer stays on file, marked, and what taught it stops being used.
        refutes = old['run']
        also.append((RUN, _key(case_id, refutes), dict(old, refuted=True), 1))
        used = {s['source'] for s in old['steps'] if s['status'] == mei.OK and mei.SOURCES[s['source']].answers == 'links'}
        for x in lessons:
            if x['status'] == 'ACTIVE' and x['first'] in used and x['partner_id'] == case['complaint']['partner_id']:
                stored = x.pop('stored')
                also.append((LESSON, x['lesson_id'], dict(x, status='SUSPENDED', reason=f'Kết luận của {case_id} bị bác bỏ.'), stored))
                suspended.append(x['lesson_id'])
    review = [r['case_id'] for r in _runs(store, mid) if refutes and r['case_id'] != case_id and r['result']['verdict'] and not r['refuted']
              and _case(mid, r['case_id'])['complaint']['partner_id'] == case['complaint']['partner_id'] and not r['result']['two_sources']
              and r['result']['duties']]
    payload = dict(out, case_id=case_id, run=len(before) + 1, refuted=False, refutes=refutes, suspended=suspended, review_cases=sorted(set(review)), options=options,
                   created_by=principal.account_id, created_at=_now(), simulation=True)
    payload['result'] = dict(out['result'], txns=list(out['result']['txns']))
    return _commit(store, mid, principal, release, request, version, mark, RUN, _key(case_id, payload['run']), payload, _view(payload), also)


def _key(case_id: str, number: int) -> str:
    return f'{case_id}-{number:04d}'


def case_file(store, state: dict, case_id: str, replay: int | None = None) -> dict:
    mid = state['ctx'].merchant_id
    case, runs = _case(mid, case_id), _runs(store, mid, case_id)
    out = dict(case_id=case_id, complaint={k: case['complaint'][k] for k in ('title', 'amount_vnd', 'partner_id', 'notices', 'opened_at')},
               runs=[_view(r) for r in runs], feedback=[r['payload'] for r in store.list(ZONE, NOTE, mid) if r['payload']['case_id'] == case_id])
    if replay is not None:
        old = next((r for r in runs if r['run'] == replay), None)
        if old is None:
            raise KeyError('unknown run')
        known = {x['lesson_id']: x for x in _lessons(store, mid)}
        again = _investigate(case, _active(dict(known[i], status='ACTIVE') for i in old['options']['lessons']), old['options'])
        out['replay'] = dict(run=replay, same=again['steps'] == old['steps'] and again['result']['verdict'] == old['result']['verdict'])
    return out


def ask_model(store, state: dict, case_id: str, llm=None) -> dict:
    """Optional explanations from the model over the records already opened. It never changes the answer."""
    runs = _runs(store, state['ctx'].merchant_id, case_id)
    read = [dict(evidence_id=r['id'], title=s['title'], content=r['text']) for s in runs[-1]['steps'] for r in s['records']] if runs else []
    return dict(vnpt_hypotheses.suggest('Khách nhận hai thông báo trừ tiền cho một hóa đơn. Đã thu mấy lần và vì sao?', mei.HYPOTHESES, read, llm=llm),
                names=mei.HYPOTHESES)


def feedback(store, state: dict, principal, case_id: str, body: dict) -> dict:
    """A person's correction is a proposal. It becomes a lesson only after a trial, and never a label."""
    ctx, release, mid = state['ctx'], state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'verdict', 'first_source', 'note'}, release)
    complaint = complaint_of(_case(mid, case_id)['complaint'])
    verdict, first, note = body.get('verdict'), body.get('first_source'), body.get('note', '')
    if verdict not in (*mei.HYPOTHESES, None) or first not in (*mei.SOURCES, None) or not (verdict or first) or not isinstance(note, str) or len(note) > 500:
        raise ValueError('a verdict or a source is required')
    mark = digest(['mei-note', case_id, verdict, first, note])
    key, now, also = 'FBK-' + digest([mid, request, mark])[:16], _now(), []
    payload = dict(feedback_id=key, case_id=case_id, verdict=verdict, first_source=first, note=note, verified=False, lesson_id=None,
                   created_by=principal.account_id, created_at=now)
    if first:
        payload['lesson_id'] = 'BH-' + digest([mid, key])[:12]
        also.append((LESSON, payload['lesson_id'], dict(lesson_id=payload['lesson_id'], partner_id=complaint.partner_id, when=complaint.context[1],
                     first=first, from_case=case_id, status='PROPOSED', trial=None, reason=None, created_by=principal.account_id, created_at=now), 0))
    return _commit(store, mid, principal, release, request, version, mark, NOTE, key, payload, payload, also)


def _trial(lesson: mei.Lesson, others: tuple) -> dict:
    """The current order against the current order plus this lesson, on verified cases that taught neither."""
    memory, cases = _history()
    n = dict(cases=0, right_before=0, right_after=0, harmed=0, cost_before=0, cost_after=0)
    for case in cases:
        complaint = complaint_of(case['complaint'])
        if not lesson.fits(complaint):
            continue
        index = index_of(case['rows'], case['complaint']['as_of'])
        old, new = (mei.investigate(index, complaint, memory, lessons=x) for x in (others, (lesson, *others)))
        right = [r['result']['verdict'] == case['verified'] for r in (old, new)]
        n['cases'] += 1
        n['right_before'] += right[0]
        n['right_after'] += right[1]
        n['harmed'] += right[0] and not right[1]
        n['cost_before'] += old['cost']
        n['cost_after'] += new['cost']
    return n


def lesson_step(store, state: dict, principal, lesson_id: str, action: str, body: dict) -> dict:
    ctx, release, mid = state['ctx'], state['release'], state['ctx'].merchant_id
    request, version = _guard(body, set(), release)
    lessons = _lessons(store, mid)
    lesson = next((x for x in lessons if x['lesson_id'] == lesson_id), None)
    if lesson is None:
        raise KeyError('unknown lesson')
    known, change = lesson.pop('stored'), {}
    if action == 'shadow':
        trial = _trial(mei.Lesson(lesson_id, lesson['partner_id'], lesson['when'], lesson['first']), _active(x for x in lessons if x is not lesson))
        good = trial['cases'] >= MIN_TRIAL and not trial['harmed'] and trial['cost_after'] <= trial['cost_before'] * (1 - MIN_GAIN)
        why = ('Quá ít ca để thử.' if trial['cases'] < MIN_TRIAL else 'Làm sai ca đang đúng.' if trial['harmed'] else
               None if good else 'Chi phí không giảm đủ 5% so với cách đang dùng.')
        change = dict(trial=trial, status='PASSED' if good else 'FAILED', reason=why)
    elif action == 'activate':
        if lesson['status'] != 'PASSED':
            raise VersionConflict('a lesson needs a passed trial first')
        change = dict(status='ACTIVE', reason=None)
    else:
        change = dict(status='SUSPENDED', reason='Người dùng tạm dừng.')
    after = dict(lesson, **change)
    mark = digest(['mei-lesson', lesson_id, action, known])
    key = 'LST-' + digest([mid, request, mark])[:16]
    return _commit(store, mid, principal, release, request, version, mark, STEP, key, dict(after, action=action, at=_now(), by=principal.account_id),
                   after, [(LESSON, lesson_id, after, known)])
