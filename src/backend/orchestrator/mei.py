"""Complaint investigations for one merchant: load, run, keep the history, learn from verified cases only.

Everything written here is a simulation record in Z8. No refund, ledger entry or message leaves the system.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from datetime import datetime
from functools import lru_cache

from backend.common.canonical import digest
from backend.investigation import complaint_policy, complaint_words, evidence_graph, mei, mei_agent, mei_groups, mei_questions, mei_similar, vnpt_hypotheses
from backend.shared_state.errors import VersionConflict

from . import mei_cases as files
from . import mei_rules
from .assurance import ZONE, _commit, _guard, _now, _repeat, _version

RUN, LESSON, NOTE, STEP = 'mei_run', 'mei_lesson', 'mei_feedback', 'mei_lesson_step'
CHECK, HANDOFF, BATCH, TRACE = 'mei_verification', 'mei_handoff', 'mei_batch', 'mei_trace'
BASIS = {'BANK_LETTER': 'Xác nhận bằng văn bản của ngân hàng', 'PARTNER_RECORD': 'Biên bản đối soát với đối tác', 'SELLER_RECORD': 'Xác nhận công nợ của bên bán'}
PROVISIONAL = {'letter': 'Kết luận tạm: sổ còn thiếu hoặc mâu thuẫn, nên phần này dựa vào thư đã được kiểm hai lần. Cần chứng từ gốc trước khi đóng.',
               'disputed': 'Kết luận tạm: các sổ cho kết luận này, nhưng có thư của bên nắm thông tin nói khác. Cần hỏi lại.', 'reference': 'Kết luận tạm: sổ giao dịch và sao kê khớp nhau, nhưng thông báo của khách ghi một mã không nguồn nào có. Cần hỏi lại khách.', 'links': 'Kết luận tạm: mới có một nguồn cho biết khoản thu trả cho hóa đơn nào.', 'charges': 'Kết luận tạm: mới có một nguồn cho biết số lần thu.'}
MAX_BATCH = 100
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
    if verdict in mei.LINKED:
        for source in ('ALLOCATION', 'INVOICES'):
            alone = mei.witness(index, complaint, source, everything['result']['txns'])
            if alone:
                memory.compare(complaint, source, alone != verdict)
    memory.hear(verdict, case.get('says'))
    memory.confirm(complaint, verdict)


# ------------------------------------------------------------------------------------------------ one merchant's complaints
@lru_cache(maxsize=1)
def _history() -> tuple[mei.Memory, tuple]:
    """The learned order, and verified cases kept apart to try a lesson on."""
    memory, trial = mei.Memory(), []
    for case in files.load('mei-history.json'):
        if case['use'] == 'learn':
            learn_case(memory, case, case['verified'])
        else:
            trial.append(case)
    return memory, tuple(trial)


def _challenged(store, mid: str, case_id: str, check: dict) -> str | None:
    # Files use Vietnam time, checks and runs use UTC.
    since = datetime.fromisoformat(check['at'])
    runs = _runs(store, mid, case_id)
    if runs and (ran := datetime.fromisoformat(runs[-1]['created_at'])) > since:
        if runs[-1]['result']['verdict'] not in (None, check['verdict']):
            return 'ANSWER_CHANGED'
        since = ran
    for kind in (files.TABLE, files.CONFIRMED, files.LETTER):
        if any(datetime.fromisoformat(r.get('received_at', r['at'])) > since for r in files.stored(store, mid, kind, case_id)):
            return 'NEW_EVIDENCE'
    return None


def _checks(store, mid: str, challenges: dict | None = None) -> dict[str, dict]:
    """The newest verification of each case. One without a verdict was withdrawn."""
    out = {}
    for row in sorted((r['payload'] for r in store.list(ZONE, CHECK, mid)), key=lambda r: (r['case_id'], r['number'])):
        out[row['case_id']] = row
    active = {}
    for cid, row in out.items():
        if row['verdict'] and row['independent']:
            reason = _challenged(store, mid, cid, row)
            if not reason:
                active[cid] = row
            elif challenges is not None:
                challenges[cid] = reason
    return active


def _memory(store, mid: str, learned: list[str]) -> mei.Memory:
    """The base history plus this merchant's own verified cases, named by verification so that an old run can be rebuilt."""
    if not learned:
        return _history()[0]
    memory = deepcopy(_history()[0])
    for key in learned:
        check = store.get(ZONE, CHECK, mid, key)
        found = files.assemble(store, mid, files.case_of(store, mid, check['case_id']), check['as_of'])
        learn_case(memory, dict(found, complaint=dict(found['complaint'], as_of=check['as_of']), says=check.get('says')), check['verdict'])
    return memory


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


# ------------------------------------------------------------------------------------------------ what complaints show together
def _newest(store, mid: str) -> dict[str, dict]:
    out = {}
    for run in _runs(store, mid):
        out[run['case_id']] = run
    return out


def _known(store, mid: str, case: Mapping, as_of: str, before: list[dict]) -> list[dict]:
    cid, cases = case['complaint']['case_id'], files.all_cases(store, mid)
    own = {s for r in before for s in r.get('states', {})} | {t['source'] for t in files.stored(store, mid, files.TABLE, cid)}
    others = [dict(case_id=k, partner_id=cases[k]['complaint']['partner_id'], as_of=r['as_of'], states=r['states'])
              for k, r in _newest(store, mid).items() if k != cid and r.get('states')]
    return mei_groups.known_bad(complaint_of(case['complaint']), as_of, others, own)


def _skip(store, mid: str, case: Mapping, as_of: str, before: list[dict]) -> list[dict]:
    """Sources not read this time: their own sync time or period says they are not ready, or other cases just found them dead."""
    now, others = _unready(store, mid, case, as_of), {k['source']: k for k in _known(store, mid, case, as_of, before)}
    return [dict(source=s, status=now[s], from_cases=others.get(s, {}).get('from_cases', []), checked=True) if s in now else others[s]
            for s in mei.SOURCES if s in now or s in others]


def _unready(store, mid: str, case: Mapping, as_of: str) -> dict[str, str]:
    found = files.assemble(store, mid, case, as_of)
    return mei.unready(index_of(found['rows'], as_of), complaint_of(found['complaint']))


def _recheck(store, mid: str, case: Mapping, run: dict | None, as_of: str) -> list[str]:
    """Sources that an open or provisional case lacked, and that became ready since. The same moment is never tried twice."""
    if not run or as_of <= run['options']['as_of']:
        return []
    if run['result'].get('provisional') == 'letter':         # a table is stronger than a letter: read it as soon as it can be used
        asked = {f['about'] for f in run['letters_used']}
        missed = {s for s, spec in mei.SOURCES.items() if spec.answers in asked} - {s['source'] for s in run['steps'] if s['status'] == mei.OK}
        return sorted(missed - set(_unready(store, mid, case, as_of)))
    question = run['result'].get('provisional') or (run['result']['needs'] if run['stop_reason'] == 'NO_SOURCE_LEFT' else None)
    if not question:
        return []
    missed = {s['source'] for s in (*run.get('skipped', ()), *run['steps']) if s.get('status') != mei.OK and mei.SOURCES[s['source']].answers == question}
    return sorted(missed - set(_unready(store, mid, case, as_of))) if missed else []


def _waits_for(run: dict | None) -> list[str]:
    """Tables that can still arrive for an open case. A clash, or a table that came without the entry, does not solve itself."""
    if not run or run['stop_reason'] != 'NO_SOURCE_LEFT':
        return []
    return [m['source'] for m in run['result']['missing'] if m['status'] in (mei.STALE, mei.LAGGING, mei.UNAVAILABLE)]


def _next_step(run: dict | None, clock: Mapping) -> str | None:
    """WAIT while a table can still arrive in time. PERSON for a clash, for nothing left to wait for, and near the legal deadline."""
    if not run or run['stop_reason'] == 'WAITING' or run['result']['verdict']:
        return None
    return 'WAIT' if _waits_for(run) and clock['status'] not in ('DUE_SOON', 'OVERDUE') else 'PERSON'


def _experience(memory: mei.Memory) -> list[dict]:
    """How often one table alone disagreed with the verified answer, by partner."""
    return [dict(partner_id=k[0], source=k[1], wrong=bad, cases=seen) for k, (bad, seen) in sorted(memory.slips.items()) if len(k) == 2 and seen]


def _patterns(store, mid: str) -> list[dict]:
    """Read from cases where a notice names an entry the records do not have."""
    cases, out = files.all_cases(store, mid), []
    for cid, run in _newest(store, mid).items():
        clash = run['stop_reason'] == 'CONFLICT' and run['result']['charged_times'] is None
        if not clash and not run['result'].get('foreign'):
            continue
        known, wanted = files.assemble(store, mid, cases[cid], run['options']['as_of']), set(run['result']['conflicting_ids'])
        entries = set(run['result']['txns']) or {r['fields']['txn_id'] for r in known['rows'] if r['kind'] in ('mei_ledger', 'mei_bank') and f"{r['kind']}:{r['key']}" in wanted}
        c = known['complaint']
        out.append(dict(case_id=cid, partner_id=c['partner_id'], channel=c.get('channel', 'VI'), notices=c['notices'], entries=sorted(entries)))
    return mei_groups.patterns(out)


def rule_new(store, state: dict, principal, body: dict, approved, candidate) -> dict:
    mid = state['ctx'].merchant_id

    def trial(rule: dict) -> dict:
        """Every complaint of the shop whose references the rule reads differently, before and after."""
        n, active = dict(cases=0, resolved=0, harmed=0, still_open=0), [x for x in mei_rules.stored(store, mid) if x['status'] == 'ACTIVE']
        for case in files.all_cases(store, mid).values():
            known = files.assemble(store, mid, case, files.latest(store, mid, case))
            old, new = (mei_rules.rewrite(known['complaint'], rules)[0] for rules in (active, [*active, rule]))
            if old == new:
                continue
            index = index_of(known['rows'], files.latest(store, mid, case))
            before, after = (mei.investigate(index, complaint_of(c), _history()[0])['result'] for c in (old, new))
            settled = lambda r: r['verdict'] is not None and not r['foreign']
            n['cases'] += 1
            n['resolved'] += settled(after) and not settled(before)
            n['harmed'] += before['verdict'] is not None and after['verdict'] != before['verdict']
            n['still_open'] += not settled(after)
        return n
    return mei_rules.create(store, state, principal, body, approved, candidate, _patterns(store, mid), trial)


def group_request(store, state: dict, partner_id: str, period: str, source: str) -> dict:
    """One text for all open cases that wait for the same table. It names transactions and no customer. Nothing is sent."""
    mid = state['ctx'].merchant_id
    group = next((g for g in _groups(store, mid) if (g['partner_id'], g['period'], g['source']) == (partner_id, period, source)), None)
    if group is None or not group['open']:
        raise KeyError('no open group')
    month, runs = f'{period[5:]}/{period[:4]}', _newest(store, mid)
    lines = [f"Kính gửi {group['provider']},", '', f"Đề nghị cung cấp {group['title'].lower()} kỳ {month} của đối tác {partner_id}.",
             f"Tài liệu này dùng cho {len(group['open'])} khiếu nại đang chờ:", '']
    for cid in group['open']:
        txns = ', '.join(runs[cid]['result']['txns']) or 'chưa xác định'
        lines.append(f'- {cid}: giao dịch {txns}')
    lines += ['', 'Bản nháp do Finora soạn từ dữ liệu mô phỏng, chưa gửi đi. Người phụ trách kiểm tra rồi tự gửi.']
    return dict(file_name=f'yeu-cau-{partner_id}-{source}-{period}.txt'.lower(), text='\n'.join(lines) + '\n')


def _groups(store, mid: str) -> list[dict]:
    cases = files.all_cases(store, mid)
    return mei_groups.groups(dict(case_id=cid, run=run, partner_id=cases[cid]['complaint']['partner_id'], period=complaint_of(cases[cid]['complaint']).period)
                             for cid, run in _newest(store, mid).items())


@lru_cache(maxsize=1)
def _past() -> tuple[dict, ...]:
    """The verified history as observations only: what was met and how it ended, without case, shop or account."""
    memory, out = _history()[0], []
    for case in files.load('mei-history.json'):
        if case['use'] == 'learn':
            c = complaint_of(case['complaint'])
            run = mei.investigate(index_of(case['rows'], case['complaint']['as_of']), c, memory)
            out.append(dict(facts=mei_similar.facts(run, *c.context), verified=case['verified']))
    return tuple(out)


def _alike(store, mid: str, case_id: str) -> dict:
    cases, runs, checks = files.all_cases(store, mid), {}, _checks(store, mid)
    for r in _runs(store, mid):
        if r['stop_reason'] != 'WAITING':
            context = complaint_of(cases[r['case_id']]['complaint']).context
            runs.setdefault(r['case_id'], []).append(dict(run=r['run'], facts=mei_similar.facts(r, *context), verdict=r['result']['verdict'], refuted=r['refuted'],
                                                          good=[s['source'] for s in r['steps'] if s['status'] == mei.OK]))
    if case_id not in runs:
        return dict(cases=[], precedent=None)
    mine = runs.pop(case_id)[-1]
    found = mei_similar.similar(mine['facts'], [dict(case_id=k, runs=v, verified=checks.get(k, {}).get('verdict')) for k, v in runs.items()])
    return dict(cases=found, precedent=mei_similar.precedent(mine['facts'], _past()) if mine['verdict'] is None else None)


def _policy(state: dict, case: Mapping, check: dict | None, *, brief: bool = False) -> dict:
    """The deadline of one complaint. A prepared demo case lives at the simulation date, a typed one at the real date."""
    demo = bool(case['rows'])
    now = state['ctx'].as_of.isoformat() if demo else files.now()
    return complaint_policy.guidance(files.load('policy-passages.json'), case['complaint'], now, closed_at=check and (now if demo else check['at']), brief=brief)


def policy_search(store, state: dict, case_id: str, query: str) -> dict:
    mid = state['ctx'].merchant_id
    return complaint_policy.look_up(files.load('policy-passages.json'), files.case_of(store, mid, case_id)['complaint'], files._text(query, 300, 'Câu hỏi', 2))


def _case_status(run, verified, challenged, handed_over, clock):
    if challenged:
        return dict(status='REOPENED', next_step='PERSON', challenge=challenged)
    status = ('VERIFIED' if verified else 'HANDED_OVER' if handed_over else 'NEW' if not run else
              'IN_PROGRESS' if run['stop_reason'] == 'WAITING' else 'ANSWERED' if run['result']['verdict'] else 'WAITING_EVIDENCE')
    return dict(status=status, next_step=None if verified else _next_step(run, clock), challenge=None)


def overview(store, state: dict) -> dict:
    mid, latest = state['ctx'].merchant_id, {}
    for run in _runs(store, mid):
        latest[run['case_id']] = run
    challenges = {}
    checks, sent = _checks(store, mid, challenges), {r['payload']['case_id'] for r in store.list(ZONE, HANDOFF, mid)}
    cases = []
    for cid, case in files.all_cases(store, mid).items():
        c, run = case['complaint'], latest.get(cid)
        times = [datetime.fromisoformat(n[1]) for n in c['notices']]
        clock = _policy(state, case, checks.get(cid), brief=True)
        cases.append(dict(case_id=cid, title=c['title'], amount_vnd=c['amount_vnd'], partner_id=c['partner_id'], at=c['notices'][0][1],
                          provisional=run and run['result'].get('provisional'), recheck=_recheck(store, mid, case, run, max(files.latest(store, mid, case), run['as_of'] if run else '')),
                          gap_seconds=int((max(times) - min(times)).total_seconds()), can_wait='later' in c, own=not case['rows'],
                          verdict=run and run['result']['verdict'], stop_reason=run and run['stop_reason'], runs=run['run'] if run else 0,
                          clock=clock, waits_for=_waits_for(run), **_case_status(run, cid in checks, challenges.get(cid), cid in sent, clock)))
    trial, checked = _history()[1], sorted(map(_check_key, checks.values()))
    memory = _memory(store, mid, checked)
    rules = mei_rules.stored(store, mid)
    used = {(x['partner_id'], x['channel'], x['prefix']) for x in rules if x['status'] == 'ACTIVE'}
    return dict(merchant_id=mid, release_id=state['release'].release_id, version=_version(store, mid), cases=cases, hypotheses=mei.HYPOTHESES,
                sources={k: s.title for k, s in mei.SOURCES.items()}, templates={k: files.tables.template(k) for k in mei.SOURCES}, basis=BASIS,
                lessons=[{k: v for k, v in x.items() if k != 'stored'} for x in _lessons(store, mid)], scores=scores(store, mid),
                groups=_groups(store, mid), rules=mei_rules.shown(rules), rule_scopes=mei_rules.SCOPES,
                patterns=[p for p in _patterns(store, mid) if (p['partner_id'], p['channel'], p['prefix']) not in used],
                says=complaint_words.SAYS, policy=dict(second_from=mei.SECOND_FROM, doubt_from=mei.DOUBT_FROM), experience=_experience(memory),
                learned_from=memory.cases, trial_cases=len(trial), source_mode='synthetic', decision_scope='SIMULATION_ONLY')


def _investigate(store, mid: str, case: dict, lessons: tuple, options: dict) -> dict:
    known = files.assemble(store, mid, case, options['as_of'])
    index, graph = index_of(known['rows'], options['as_of']), evidence_graph.Graph()
    wanted, skip = set(options.get('rules', ())), options.get('known', [])
    asked, rewritten = mei_rules.rewrite(known['complaint'], [x for x in mei_rules.stored(store, mid) if x['rule_id'] in wanted])
    out = mei.investigate(index, complaint_of(asked), _memory(store, mid, options.get('learned', [])), lessons=lessons,
                          cross_check=options['cross_check'], limit=options['steps'], graph=graph,
                          prerequisites_only=options.get('prerequisites_only', False),
                          known={k['source']: k['status'] for k in skip}, second_from=options.get('second_from'),
                          doubt_from=options.get('doubt_from'), says=options.get('says'), opened=options.get('opened'), findings=options.get('findings'))
    rows = {r.id: r for r in index.rows.values()}
    questions = mei_questions.questions(complaint_of(asked), dict(out, incomplete=out['result']['incomplete']), rows, options.get('claims', ()),
                                        [r for r in files.stored(store, mid, files.CONFIRMED, case['complaint']['case_id']) if r['at'] <= options['as_of']])
    for step in out['steps']:
        step['records'] = [dict(id=i, text=_say(rows[i]), available_at=rows[i].available_at) for i in step['row_ids']]
    states = {s['source']: [{k: r.fields[k] for k in ('period', 'synced_to')} for r in index.rows.values()
                            if r.kind == 'mei_state' and r.fields['source'].split(':')[0] == s['source']] for s in (*out['steps'], *(k for k in skip if k.get('checked')))}
    skipped = [dict(k, title=mei.SOURCES[k['source']].title, cost=mei.SOURCES[k['source']].cost) for k in skip]
    return dict(out, states=states, skipped=skipped, questions=questions, rewritten=rewritten, receipts=files.receipt_modes(store, mid, case['complaint']['case_id'], options['as_of']))


def _overrule(old: dict, partner_id: str, lessons: list[dict]) -> tuple[list, list[str]]:
    """An answer proved wrong stays on file, marked, and the lessons behind it stop being used."""
    also = [(RUN, _key(old['case_id'], old['run']), dict(old, refuted=True), 1)]
    used, suspended = {s['source'] for s in old['steps'] if s['status'] == mei.OK and mei.SOURCES[s['source']].answers == 'links'}, []
    for x in lessons:
        if x['status'] == 'ACTIVE' and x['first'] in used and x['partner_id'] == partner_id:
            stored = x.pop('stored')
            also.append((LESSON, x['lesson_id'], dict(x, status='SUSPENDED', reason=f"Kết luận của {old['case_id']} bị bác bỏ."), stored))
            suspended.append(x['lesson_id'])
    return also, suspended


def _standing(runs: list[dict]) -> dict | None:
    return next((r for r in reversed(runs) if r['result']['verdict'] and not r['refuted']), None)


def _similar(store, mid: str, case_id: str, partner_id: str) -> list[str]:
    """Other answers of the same partner that rest on one source for the duty."""
    cases = files.all_cases(store, mid)
    return sorted({r['case_id'] for r in _runs(store, mid) if r['case_id'] != case_id and r['result']['verdict'] and not r['refuted'] and r['result']['duties']
                   and not r['result']['two_sources'] and cases[r['case_id']]['complaint']['partner_id'] == partner_id})


def investigate(store, state: dict, principal, case_id: str, body: dict) -> dict:
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'steps', 'cross_check', 'later', 'reread'}, release)
    case = files.case_of(store, mid, case_id)
    steps, cross, later, reread = body.get('steps'), body.get('cross_check', False), body.get('later', False), body.get('reread', False)
    if (steps is not None and (type(steps) is not int or not 1 <= steps <= len(mei.SOURCES))) or any(type(x) is not bool for x in (cross, later, reread)):
        raise ValueError('steps, cross_check, later and reread are not valid')
    if later and 'later' not in case['complaint']:
        raise ValueError('nothing new is expected for this case')
    lessons = _lessons(store, mid)
    payload, also, mark = _run(store, mid, principal, case, lessons, steps=steps, cross=cross, later=later, reread=reread)
    if payload['stop_reason'] != 'WAITING' and not _repeat(store, mid, request, mark):
        traced = _trace(store, mid, case, payload)               # the model works here, before anything is written
        if traced:
            if traced['findings']:
                payload, also, _ = _run(store, mid, principal, case, lessons, steps=steps, cross=cross, later=later, reread=reread, findings=traced['findings'])
            payload['agent'] = traced
            if not traced.get('reused') and traced['status'] == 'DONE':
                also = [*also, (TRACE, traced['key'], dict(traced, case_id=case_id, at=_now()), 0)]
    return _commit(store, mid, principal, release, request, version, mark, RUN, _key(case_id, payload['run']), payload, payload, also)


def _trace(store, mid: str, case: Mapping, run: Mapping) -> dict | None:
    """Let the agent trace the letters of this case, when there are any. The same letters over the same tables are read once."""
    cid, as_of = case['complaint']['case_id'], run['options']['as_of']
    letters = files.letters(store, mid, cid)
    if not letters:
        return None
    r = run['result']
    key = f'{cid}-' + digest([[x['letter'] for x in letters], as_of, r['needs'], r['verdict'], r['conflicting_ids'], r['decisive_ids']])[:12]
    if done := store.get(ZONE, TRACE, mid, key):
        return dict(done, reused=True)
    known = files.assemble(store, mid, case, as_of)
    return dict(mei_agent.trace(index_of(known['rows'], as_of), complaint_of(known['complaint']), r, letters), key=key)


def _run(store, mid: str, principal, case: dict, lessons: list[dict], *, steps=None, cross=False, later=False, reread=False, books: dict | None = None, findings: dict | None = None) -> tuple[dict, list, str]:
    """One investigation, not stored yet. ``books`` are the tables this batch has opened so far, and gains the ones read here."""
    case_id, partner, before = case['complaint']['case_id'], case['complaint']['partner_id'], _runs(store, mid, case['complaint']['case_id'])
    # What a case already knows is never forgotten: a newer cut or a second source stays in use for every later run.
    as_of = max([files.latest(store, mid, case, later), *(r['options']['as_of'] for r in before)])
    options = dict(as_of=as_of, steps=steps, prerequisites_only=books is not None, cross_check=cross or any(r['options']['cross_check'] for r in before),
                   lessons=[x['lesson_id'] for x in lessons if x['status'] == 'ACTIVE'],
                   learned=sorted(_check_key(c) for cid, c in _checks(store, mid).items() if cid != case_id),
                   rules=[x['rule_id'] for x in mei_rules.stored(store, mid) if x['status'] == 'ACTIVE'],
                   known=[] if reread else _skip(store, mid, case, as_of, before),
                   second_from=mei.SECOND_FROM, doubt_from=mei.DOUBT_FROM, says=files.says(store, mid, case_id), claims=files.claims(store, mid, case_id))
    mine = {}
    if books is not None:
        known = files.assemble(store, mid, case, as_of)
        index, complaint = index_of(known['rows'], as_of), complaint_of(known['complaint'])
        mine = {s: mei.book(index, complaint, s) for s in mei.SOURCES}
        if opened := {s: books[b] for s, b in mine.items() if b in books}:
            options['opened'] = opened
    mark = digest(['mei', case_id, options, len(before)])
    if findings:
        options['findings'] = findings
    out = _investigate(store, mid, case, _active(lessons), options)
    for step in out['steps']:
        if mine.get(step['source']):
            books.setdefault(mine[step['source']], case_id)
    also, suspended, old = [], [], _standing(before)
    refutes = old['run'] if old and out['stop_reason'] != 'WAITING' and out['result']['verdict'] != old['result']['verdict'] else None
    if refutes:
        also, suspended = _overrule(old, partner, lessons)
    check, verdict = _checks(store, mid).get(case_id), out['result']['verdict']
    payload = dict(out, case_id=case_id, run=len(before) + 1, refuted=bool(check and verdict and verdict != check['verdict']), refutes=refutes, suspended=suspended,
                   review_cases=_similar(store, mid, case_id, partner) if refutes else [], options=options,
                   created_by=principal.account_id, created_at=_now(), simulation=True)
    payload['result'] = dict(out['result'], txns=list(out['result']['txns']))
    return payload, also, mark


def batch(store, state: dict, principal, body: dict) -> dict:
    """Investigate several cases in one go, opening each table once. Without ``cases`` it runs those whose missing table has arrived.

    Every case keeps its own evidence, answer and history. ``later`` moves the prepared demo cases to the moment their late tables arrive."""
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'cases', 'later'}, release)
    wanted, later = body.get('cases'), body.get('later', False)
    if type(later) is not bool or (later and wanted is not None):
        raise ValueError('later is only for cases that wait')
    if wanted is not None and (not isinstance(wanted, list) or not 1 <= len(wanted) <= MAX_BATCH or any(not isinstance(c, str) for c in wanted) or len(set(wanted)) != len(wanted)):
        raise ValueError(f'Chọn từ 1 đến {MAX_BATCH} khiếu nại, không trùng nhau.')
    mark = digest(['mei-batch', wanted, later])
    if done := _repeat(store, mid, request, mark):
        return done
    if wanted is None:
        newest, every = _newest(store, mid), files.all_cases(store, mid)
        moment = lambda case: files.latest(store, mid, case, later and 'later' in case['complaint'])
        chosen = [case for cid, case in every.items() if _recheck(store, mid, case, newest.get(cid), moment(case))][:MAX_BATCH]
    else:
        chosen = [files.case_of(store, mid, cid) for cid in wanted]
    if not chosen:
        return dict(cases=[], cost=0, saved=0, version=_version(store, mid), repeated=False)
    group = lambda case: (case['complaint']['partner_id'], complaint_of(case['complaint']).period)
    place = {g: i for i, g in enumerate(dict.fromkeys(map(group, chosen)))}
    lessons, books, runs, also = _lessons(store, mid), {}, [], []
    for case in sorted(chosen, key=lambda c: place[group(c)]):
        payload, more, _ = _run(store, mid, principal, case, lessons, later=later and 'later' in case['complaint'], books=books)
        for x in lessons:                                    # a lesson stopped by one case is not used, or stopped again, by the next
            if x['lesson_id'] in payload['suspended']:
                x['status'] = 'SUSPENDED'
        runs.append(payload)
        also += [(RUN, _key(payload['case_id'], payload['run']), payload, 0), *more]
    row = lambda p: dict(case_id=p['case_id'], run=p['run'], verdict=p['result']['verdict'], provisional=p['result']['provisional'], stop_reason=p['stop_reason'], cost=p['cost'], refutes=p['refutes'])
    shared = [s['source'] for p in runs for s in p['steps'] if s.get('shared_from')]
    out = dict(cases=[row(p) for p in runs], cost=sum(p['cost'] for p in runs), saved=sum(mei.SOURCES[s].cost for s in shared))
    key = 'LO-' + digest([mid, request, mark])[:16]
    return _commit(store, mid, principal, release, request, version, mark, BATCH, key, dict(out, created_by=principal.account_id, at=_now(), simulation=True), out, also)


def _key(case_id: str, number: int) -> str:
    return f'{case_id}-{number:04d}'


def _check_key(check: dict) -> str:
    return _key(check['case_id'], check['number'])


def _of_case(store, mid: str, kind: str, case_id: str) -> list[dict]:
    return [r['payload'] for r in store.list(ZONE, kind, mid) if r['payload']['case_id'] == case_id]


def case_file(store, state: dict, case_id: str, replay: int | None = None) -> dict:
    mid = state['ctx'].merchant_id
    case, runs = files.case_of(store, mid, case_id), _runs(store, mid, case_id)
    challenges = {}
    check = _checks(store, mid, challenges).get(case_id)
    out = dict(case_id=case_id, complaint={k: case['complaint'][k] for k in ('title', 'amount_vnd', 'partner_id', 'account', 'notices', 'opened_at')},
               runs=runs, letters=files.letters(store, mid, case_id), sample_letters=len(files.sample_letters(case_id)), senders={k: v[0] for k, v in mei_agent.SENDERS.items()}, statements=files.statements(store, mid, case_id), sample_words=case['complaint'].get('words'), feedback=_of_case(store, mid, NOTE, case_id), handoffs=_of_case(store, mid, HANDOFF, case_id),
               verifications=_of_case(store, mid, CHECK, case_id), has_sample=(files.FOLDER / f'bien-nhan-{case_id}.png').is_file(),
               similar=_alike(store, mid, case_id), policy=_policy(state, case, check), **files.attachments(store, mid, case_id))
    out.update(_case_status(runs[-1] if runs else None, check, challenges.get(case_id), out['handoffs'], out['policy']['clock']))
    if replay is not None:
        old = next((r for r in runs if r['run'] == replay), None)
        if old is None:
            raise KeyError('unknown run')
        known = {x['lesson_id']: x for x in _lessons(store, mid)}
        again = _investigate(store, mid, case, _active(dict(known[i], status='ACTIVE') for i in old['options']['lessons']), old['options'])
        out['replay'] = dict(run=replay, same=again['steps'] == old['steps'] and again['result']['verdict'] == old['result']['verdict'])
    return out


# ------------------------------------------------------------------------------------------------ handing over, verifying, scoring
def handoff(store, state: dict, principal, case_id: str, body: dict) -> dict:
    """Record that a person passes the file on. Nothing is sent and no money moves."""
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'to', 'note'}, release)
    files.case_of(store, mid, case_id)
    runs, sent = _runs(store, mid, case_id), _of_case(store, mid, HANDOFF, case_id)
    if not runs or runs[-1]['stop_reason'] == 'WAITING':
        raise VersionConflict('investigate the case before handing it over')
    to, note = files._text(body.get('to'), 80, 'Người nhận', 2), files._text(body['note'], 500, 'Ghi chú') if body.get('note') else ''
    mark = digest(['mei-handoff', case_id, to, note, runs[-1]['run']])
    payload = dict(case_id=case_id, number=len(sent) + 1, to=to, note=note, run=runs[-1]['run'], sent_outside=False, created_by=principal.account_id, at=_now())
    return _commit(store, mid, principal, release, request, version, mark, HANDOFF, _key(case_id, payload['number']), payload, payload)


def verify(store, state: dict, principal, case_id: str, body: dict) -> dict:
    """The outcome proved by a document from outside. Only this scores the answers and teaches the reading order.

    A person who already gave an opinion on the case cannot also be its independent check.
    """
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'verdict', 'basis', 'reference', 'note'}, release)
    case, verdict, basis = files.case_of(store, mid, case_id), body.get('verdict'), body.get('basis')
    if verdict not in (*mei.HYPOTHESES, None) or basis not in BASIS:
        raise ValueError('Chọn kết quả và loại căn cứ.')
    runs, past = _runs(store, mid, case_id), _of_case(store, mid, CHECK, case_id)
    reference, note = files._text(body.get('reference'), 120, 'Số hoặc mã văn bản', 3), files._text(body['note'], 500, 'Ghi chú') if body.get('note') else ''
    independent = all(n['created_by'] != principal.account_id for n in _of_case(store, mid, NOTE, case_id) if n['verdict'])
    mark = digest(['mei-check', case_id, verdict, basis, reference, note, len(past)])
    also, suspended, old, refutes = [], [], _standing(runs), None
    if verdict and independent and old and old['result']['verdict'] != verdict:
        refutes = old['run']
        also, suspended = _overrule(old, case['complaint']['partner_id'], _lessons(store, mid))
    payload = dict(case_id=case_id, number=len(past) + 1, verdict=verdict, basis=basis, reference=reference, note=note, independent=independent, says=files.says(store, mid, case_id),
                   as_of=max([files.latest(store, mid, case), *(r['options']['as_of'] for r in runs)]), refutes=refutes, suspended=suspended,
                   review_cases=_similar(store, mid, case_id, case['complaint']['partner_id']) if refutes else [], created_by=principal.account_id, at=_now())
    return _commit(store, mid, principal, release, request, version, mark, CHECK, _check_key(payload), payload, payload, also)


def scores(store, mid: str) -> dict:
    """The AI's first answer, its last one and the person's opinion, each against the independent outcome. Unverified cases are only counted."""
    runs, notes, rows = {}, {}, []
    for r in _runs(store, mid):
        if r['stop_reason'] != 'WAITING':
            runs.setdefault(r['case_id'], []).append(r)
    for n in sorted((r['payload'] for r in store.list(ZONE, NOTE, mid)), key=lambda n: n['created_at']):
        if n['verdict']:
            notes[n['case_id']] = n['verdict']
    checks, modes = _checks(store, mid), {}
    for r in files.stored(store, mid, files.RECEIPT):
        modes[r['mode']] = modes.get(r['mode'], 0) + 1
    for cid, check in checks.items():
        mine = runs.get(cid)
        if not mine:
            continue
        # A source read again at the same moment was already paid for, so it is neither a new cost nor a saving.
        reads = {(r['options']['as_of'], s['source']): s['cost'] for r in mine for s in r['steps']}
        rows.append(dict(case_id=cid, verified=check['verdict'], ai_first=mine[0]['result']['verdict'], ai_last=mine[-1]['result']['verdict'],
                         person=notes.get(cid), read_cost=sum(reads.values()), basis=check['basis'], reference=check['reference']))
    right = lambda name: sum(r[name] == r['verified'] for r in rows)
    wrong = lambda r, name: r[name] is not None and r[name] != r['verified']
    cost, last = sum(r['read_cost'] for r in rows), right('ai_last')
    return dict(cases=len(rows), unverified=len(set(runs) - {r['case_id'] for r in rows}), ai_first_right=right('ai_first'), ai_last_right=last,
                ai_open=sum(r['ai_last'] is None for r in rows), person_given=sum(r['person'] is not None for r in rows), person_right=right('person'),
                both_wrong=sum(wrong(r, 'ai_first') and wrong(r, 'person') for r in rows), refuted=sum(x['refuted'] for v in runs.values() for x in v),
                read_cost=cost, cost_per_correct=round(cost / last, 2) if last else None, receipts=modes, rows=rows)


def dossier(store, state: dict, case_id: str) -> dict:
    """The file as plain text for the person who decides. It repeats stored facts and adds none."""
    seen = case_file(store, state, case_id)
    if not seen['runs']:
        raise KeyError('nothing was investigated yet')
    c, run, money = seen['complaint'], seen['runs'][-1], lambda n: f'{n:,}'.replace(',', '.') + ' đồng'
    r, records = run['result'], {x['id']: x for s in run['steps'] for x in s['records']}
    lines = [f'# Hồ sơ điều tra {case_id}', '', 'Dữ liệu mô phỏng. Hồ sơ này không ra lệnh hoàn tiền hay ghi sổ.' if files.all_cases(store, state['ctx'].merchant_id)[case_id]['rows']
             else 'Hồ sơ lập trên bản mô phỏng, dựa vào tệp người dùng đính kèm. Không ra lệnh hoàn tiền hay ghi sổ.', '',
             f"Khiếu nại: {c['title']}. Số tiền mỗi thông báo: {money(c['amount_vnd'])}. Đối tác: {c['partner_id']}. Tài khoản: {c['account']}.",
             *(f'- Thông báo {i}, lúc {at}' + (f', mã giao dịch {ref}' if ref else '') for i, at, ref in c['notices']), '',
             '## 1. Có thu trùng không?', mei.HYPOTHESES.get(r['verdict'], 'Chưa kết luận được.') + '.']
    if r['charged_times'] is not None:
        lines.append(f"Số lần thu: {r['charged_times']}." + (f" Đã hoàn: {money(r['returned_vnd'])}." if r['returned_vnd'] is not None else '')
                     + (f" Cần xem xét hoàn: {money(r['review_refund_vnd'])}." if r['review_refund_vnd'] else ''))
    if r.get('provisional'):
        lines.append(PROVISIONAL[r['provisional']])
    for f in run.get('letters_used', ()):
        lines.append(f"Theo thư {f['letter']} ({mei_agent.SENDERS[f['sender']][0]}): {mei_agent.SAY[f['value']]}. Trích: \"{f['quote']}\"")
    if run.get('questions'):
        lines += ['', '## Chỗ mâu thuẫn cần hỏi lại', *(f"- Hỏi {q['to']}: {q['question']} ({q['between'][0]}; {q['between'][1]})" for q in run['questions'])]
    clock, clause = seen['policy']['clock'], seen['policy']['clause']
    lines += ['', '## Hạn xử lý', f"{complaint_policy.say(clock)} Căn cứ: {clause['where']}, {clause['title']}. {clock['calendar']}"]
    lines += ['', '## 2. Bằng chứng', *(f"- {records[i]['text']} (`{i}`, có từ {records[i]['available_at']})" for i in dict.fromkeys(r['decisive_ids'] + r['conflicting_ids']) if i in records),
              '', '## 3. Đã đọc gì và vì sao dừng', *(f"- {s['title']}: {s['status']}. {s['why']}" for s in run['steps']),
              f"Lý do dừng: {run['stop_reason']}. Chi phí {run['cost']} đơn vị, chờ {run['minutes']} phút (giả định). Dữ liệu tới {run['as_of']}.", '',
              '## 4. Điều gì có thể làm thay đổi kết luận?', *([r['could_change']] if r['could_change'] else []),
              *(f"- Đề nghị cung cấp: {m['ask']}. Bên cung cấp: {m['provider']}. Lý do: {m['why']}." for m in r['missing']), '',
              '## Khả năng đã loại', *(f"- {mei.HYPOTHESES[x['hypothesis']]}: {x['why']}" for x in r['rejected']), '', '## Lịch sử',
              *(f"- Lần {x['run']}: {mei.HYPOTHESES.get(x['result']['verdict'], 'chưa kết luận')}" + (' (đã bị bác bỏ)' if x['refuted'] else '') for x in seen['runs']),
              *(f"- Ý kiến chuyên viên, chưa kiểm chứng: {mei.HYPOTHESES.get(n['verdict'], 'không nêu kết luận')}. {n['note']}" for n in seen['feedback']),
              *(f"- Xác minh: {mei.HYPOTHESES.get(v['verdict'], 'đã rút')}. {BASIS[v['basis']]}, {v['reference']}" + ('' if v['independent'] else ' (không độc lập)') for v in seen['verifications']),
              *(f"- Chuyển cho {h['to']}, dựa trên lần {h['run']}. {h['note']}" for h in seen['handoffs'])]
    return dict(case_id=case_id, file_name=f'ho-so-{case_id}.md', text='\n'.join(lines) + '\n')


def ask_model(store, state: dict, case_id: str, llm=None) -> dict:
    """Optional explanations from the model over the records already opened. It never changes the answer."""
    files.case_of(store, state['ctx'].merchant_id, case_id)
    runs = _runs(store, state['ctx'].merchant_id, case_id)
    read = [dict(evidence_id=r['id'], title=s['title'], content=r['text']) for s in runs[-1]['steps'] for r in s['records']] if runs else []
    return dict(vnpt_hypotheses.suggest('Khách nhận hai thông báo trừ tiền cho một hóa đơn. Đã thu mấy lần và vì sao?', mei.HYPOTHESES, read, llm=llm),
                names=mei.HYPOTHESES)


def feedback(store, state: dict, principal, case_id: str, body: dict) -> dict:
    """A person's correction is a proposal. It becomes a lesson only after a trial, and never a label."""
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'verdict', 'first_source', 'note'}, release)
    complaint = complaint_of(files.case_of(store, mid, case_id)['complaint'])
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


def _trial(lesson: mei.Lesson, others: tuple, memory: mei.Memory | None = None) -> dict:
    """The current order against the current order plus this lesson, on verified cases that taught neither."""
    base, cases = _history()
    memory, n = memory or base, dict(cases=0, right_before=0, right_after=0, harmed=0, cost_before=0, cost_after=0)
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
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, set(), release)
    lessons = _lessons(store, mid)
    lesson = next((x for x in lessons if x['lesson_id'] == lesson_id), None)
    if lesson is None:
        raise KeyError('unknown lesson')
    known, change = lesson.pop('stored'), {}
    if action == 'shadow':
        trial = _trial(mei.Lesson(lesson_id, lesson['partner_id'], lesson['when'], lesson['first']), _active(x for x in lessons if x is not lesson),
                       _memory(store, mid, sorted(map(_check_key, _checks(store, mid).values()))))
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
