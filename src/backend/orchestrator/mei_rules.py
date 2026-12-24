"""How a partner writes its references, learned from several complaints: proposed, confirmed, attacked, tried, approved, stopped.

A rule only changes how a reference printed on a notice is read. It never touches an entry, an amount or the standard of proof.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from backend.common.canonical import digest
from backend.financial_intelligence import rule_probe
from backend.shared_state.errors import VersionConflict

from .assurance import ZONE, _commit, _guard, _now

RULE, RULE_STEP = 'mei_rule', 'mei_rule_step'
SCOPES = {'exact': 'Đúng phạm vi đối tác đã xác nhận', 'any_partner': 'Mọi đối tác', 'any_time': 'Mọi thời điểm'}


def stored(store, mid: str) -> list[dict]:
    return sorted((dict(r['payload'], stored=r['version']) for r in store.list(ZONE, RULE, mid)), key=lambda x: x['created_at'])


def shown(rules: Iterable[Mapping]) -> list[dict]:
    return [{k: v for k, v in x.items() if k != 'stored'} for x in rules]


def read_reference(rule: Mapping, ref: str, partner_id: str, channel: str, day: str) -> str:
    fits = partner_id == rule['partner_id'] and channel == rule['channel'] and rule['effective_from'] <= day
    return ref[len(rule['prefix']):] if fits and ref.startswith(rule['prefix']) and len(ref) > len(rule['prefix']) else ref


def rewrite(complaint: Mapping, rules: Iterable[Mapping]) -> tuple[dict, list[dict]]:
    """The complaint as the rules read it, and what was read differently. Each reference is changed at most once."""
    notices, changed, rules = [], [], list(rules)
    for nid, at, ref in complaint['notices']:
        for rule in rules if ref else ():
            new = read_reference(rule, ref, complaint['partner_id'], complaint.get('channel', 'VI'), at[:10])
            if new != ref:
                changed.append({'notice': nid, 'from': ref, 'to': new, 'rule_id': rule['rule_id']})
                ref = new
                break
        notices.append([nid, at, ref])
    return dict(complaint, notices=notices), changed


def create(store, state: dict, principal, body: dict, approved, candidate, patterns: Iterable[Mapping], trial: Callable[[dict], dict]) -> dict:
    """``approved`` is what the partner confirmed. ``candidate`` is the scope somebody wants to use, and it is attacked first."""
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, {'partner_id', 'channel', 'prefix', 'effective_from', 'reference', 'scope'}, release)
    pattern = next((p for p in patterns if (p['partner_id'], p['channel'], p['prefix']) == (approved.partner_id, approved.rail, approved.prefix)), None)
    if pattern is None:
        raise ValueError('Chưa có từ 3 khiếu nại cùng cho thấy cách ghi mã này.')
    scope, start = body.get('scope'), approved.effective_from.isoformat()
    mark = digest(['mei-rule', approved.partner_id, approved.rail, approved.prefix, start, approved.source_ref, scope, pattern['cases']])
    key = 'LG-' + digest([mid, request, mark])[:12]
    rule = dict(rule_id=key, partner_id=approved.partner_id, channel=approved.rail, prefix=approved.prefix, effective_from=start, reference=approved.source_ref,
                scope=scope, from_cases=pattern['cases'], sample=pattern['sample'], created_by=principal.account_id, created_at=_now(), approved_by=None)
    attack = rule_probe.probe(approved, candidate)
    result = trial(rule) if attack['verdict'] == rule_probe.REVIEW_REQUIRED else None
    status = 'BLOCKED' if attack['verdict'] == rule_probe.BLOCKED else 'FAILED' if not result or result['harmed'] or not result['resolved'] else 'PASSED'
    why = {'BLOCKED': 'Tìm được giao dịch mà luật này đọc sai.', 'PASSED': None,
           'FAILED': 'Chưa thử xong trong thời gian cho phép.' if not result else 'Làm đổi kết luận đang có.' if result['harmed'] else 'Không giúp thêm khiếu nại nào.'}
    rule.update(status=status, reason=why[status], trial=result,
                attack={k: attack[k] for k in ('verdict', 'cases', 'violation', 'input_rows')} | dict(family=attack.get('family')))
    return _commit(store, mid, principal, release, request, version, mark, RULE, key, rule, rule)


def step(store, state: dict, principal, rule_id: str, action: str, body: dict) -> dict:
    release, mid = state['release'], state['ctx'].merchant_id
    request, version = _guard(body, set(), release)
    rule = next((x for x in stored(store, mid) if x['rule_id'] == rule_id), None)
    if rule is None:
        raise KeyError('unknown rule')
    known = rule.pop('stored')
    if action == 'activate':
        if rule['status'] not in ('PASSED', 'SUSPENDED') or rule['trial'] is None:
            raise VersionConflict('a rule needs a passed trial first')
        if rule['created_by'] == principal.account_id:
            raise ValueError('Người đề xuất không được tự duyệt. Cần một người khác.')
        after = dict(rule, status='ACTIVE', reason=None, approved_by=principal.account_id)
    else:
        if rule['status'] != 'ACTIVE':
            raise VersionConflict('only a rule in use can be stopped')
        after = dict(rule, status='SUSPENDED', reason='Người dùng tạm dừng.')
    mark = digest(['mei-rule-step', rule_id, action, known])
    key = 'LGS-' + digest([mid, request, mark])[:16]
    return _commit(store, mid, principal, release, request, version, mark, RULE_STEP, key,
                   dict(rule_id=rule_id, action=action, at=_now(), by=principal.account_id), after, [(RULE, rule_id, after, known)])
