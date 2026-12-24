"""Translate a candidate into advice grounded in exposed evidence."""
from __future__ import annotations

from dataclasses import replace
import re

from backend.agents.pii import REDACTED
from backend.contracts.models import Claim, InvestigationReport
from backend.governance.validation import (case_wording_issue, check_narrative, grounded_facts, group_money, text_facts,
                                           unsupported_penalty_claim, validate_amounts, validate_claims)

from .case_file import TEXT_FIELD
from .links import MAX_LINKS, checked_links, quoted
from .simulation import SIMULATION_REF
from .tools import TEXT, InvestigationTools, bounded_list, object_schema


STATUS = {'enum': ['unknown', 'suspected', 'verified']}
VALUE = {'type': ['string', 'integer', 'null', 'boolean'], 'maxLength': 180}
RELATION = {'enum': ['eq', 'gt', 'lt', 'before', 'after', 'missing', 'present', 'mentions']}
NARRATIVE = {'type': 'string', 'minLength': 1, 'maxLength': 900}
GAP = object_schema({'ref': TEXT, 'field': TEXT, 'what': TEXT,
                     'holder': {'enum': ['accountant', 'payment_provider', 'carrier', 'bank', 'platform']}},
                    'ref', 'field', 'what', 'holder')
AGAINST = object_schema({'kind': {'enum': ['engine_cause', 'knowledge', 'similar_case', 'expected_step']},
                         'target': TEXT}, 'kind', 'target')
CLAIM = object_schema({'statement': TEXT, 'ref': TEXT, 'field': TEXT, 'relation': RELATION,
                       'value': VALUE, 'stance': {'enum': ['supporting', 'contradicting']}, 'against': AGAINST},
                      'statement', 'ref', 'field', 'relation', 'value', 'stance')
SCHEMA = object_schema({
    'claims': bounded_list(CLAIM), 'cause_status': STATUS, 'amount_at_stake_vnd': {'type': ['integer', 'null']},
    'cause_codes': bounded_list(TEXT), 'ai_assessment': {'enum': ['agrees', 'alternative_suspected', 'insufficient']},
    'explanation': object_schema({'accountant': NARRATIVE, 'owner': NARRATIVE}, 'accountant', 'owner'),
    'missing_data': bounded_list(GAP, 5), 'knowledge_used': bounded_list(TEXT, 5),
    'similar_cases': bounded_list(TEXT, 5), 'questions_for_accountant': bounded_list(GAP, 5),
    'proposed_hypotheses': bounded_list(object_schema({'code': TEXT, 'statement': TEXT, 'refs': bounded_list(TEXT)},
                                                     'code', 'statement', 'refs'), 5),
    'proposed_links': bounded_list(object_schema({'source': TEXT, 'target': TEXT}, 'source', 'target'), MAX_LINKS),
}, 'claims')

_RELATIONS_VI = {'eq': 'bằng', 'gt': 'lớn hơn', 'lt': 'nhỏ hơn', 'before': 'trước', 'after': 'sau',
                 'missing': 'chưa có giá trị', 'present': 'có giá trị', 'mentions': 'có ghi'}

# A trial narrows what to look for. Prose may not turn it into proof.
_TRIAL_AS_PROOF = re.compile(r'\b(?:phép thử|thử phân bổ|mô phỏng|giả lập)(?:\s+(?!chưa|không|cần|chờ|để)\w+){0,3}'
                             r'\s+(?:chứng minh|chứng tỏ|khẳng định|xác nhận|xác minh)\b', re.I)


def _statement(claim: Claim) -> str:
    suffix = '' if claim.relation in {'present', 'missing'} else f' {claim.value}'
    return f'{claim.ref} — {claim.field}: {_RELATIONS_VI[claim.relation]}{suffix}.'


def _facts(base: InvestigationReport, tools: InvestigationTools):
    numbers, dates = grounded_facts(*tools.allowed_records.values(), [step.to_dict() for step in tools.scope.trace],
                                    base.amount_at_stake_vnd)
    said = text_facts(*(row[TEXT_FIELD] for row in tools.allowed_records.values() if row.get(TEXT_FIELD)))
    return numbers | said[0], dates | said[1]


def narrative_issue(text: str, facts: tuple[set, set], *, in_transit: bool, settled: bool) -> str | None:
    if _TRIAL_AS_PROOF.search(text):
        return 'simulation_is_not_evidence'
    return check_narrative(text, *facts, in_transit=in_transit, settled=settled)


def _counted_capture(scope, ref: str) -> bool:
    # The trace can include failed attempts. Only the retained capture operands
    # of the released finding may challenge its original gross excess.
    for finding in scope.findings:
        if finding.code != 'DUPLICATE_CAPTURE' or ref not in finding.evidence:
            continue
        order = scope.records.get(f'sales_orders:{finding.scope_id}')
        refs = {key for key in finding.evidence if key.startswith('payments:')}
        amounts = [scope.records[key].get('amount_vnd') for key in refs if key in scope.records]
        if not order or len(amounts) != len(refs) or not all(type(n) is int and n > 0 for n in amounts):
            continue
        payable = order.get('customer_payable_vnd')
        total = sum(amounts)
        if (type(payable) is int and total > payable and total - payable == finding.details.get('original_vnd')
                and any(step.step == 'payment' and refs <= set(step.source_refs)
                        and step.expected_vnd == payable and step.actual_vnd == total for step in scope.trace)):
            return True
    return False


def _against(item: dict, tools: InvestigationTools) -> dict | None:
    """A valid ID alone proves neither relevance nor the direction of a contradiction."""
    against = item.get('against') or {}
    kind, target = against.get('kind'), against.get('target')
    scope = tools.scope
    ref, field, relation = item['ref'], item['field'], item['relation']
    record = scope.records.get(ref)
    if not record:
        return None
    # What a customer, carrier or colleague wrote about this order may question the cause. It stays a statement to verify.
    if (kind == 'engine_cause' and target in scope.codes and field == TEXT_FIELD and relation == 'mentions'
            and (record.key if record.collection == 'sales_orders' else record.get('order_id'))
            in {order.order_id for order in scope.orders}):
        return against
    if (kind == 'engine_cause' and target == 'DUPLICATE_CAPTURE' and record.collection == 'payments'
            and field == 'status' and relation == 'eq' and item['value'] == record.get(field) == 'failed'
            and _counted_capture(scope, ref)):
        return against
    cod = record.collection == 'cod_shipments' and any(
        finding.code == 'COD_NOT_REMITTED' and ref in finding.evidence for finding in scope.findings)
    if kind == 'engine_cause' and target == 'COD_NOT_REMITTED' and cod:
        if ((field == 'remitted_at' and relation in {'present', 'eq'} and record.get(field) is not None)
                or (field == 'remittance_status' and relation == 'eq' and item['value'] == 'remitted')):
            return against
    # An unallocated credit of the exact amount may be the money the engine could not find.
    if (kind == 'engine_cause' and target == 'FALSE_PAYMENT_SUCCESS' and ref in scope.open_matches[0]
            and field == 'amount_vnd' and relation == 'eq' and item['value'] == record.get(field)):
        return against
    # A missing remittance challenges the expected flow, not the overdue finding.
    # Context retrieved from another case cannot independently refute a current fact.
    if kind != 'expected_step':
        return None
    for step in scope.trace:
        if step.step != target:
            continue
        if (cod and field == 'remitted_at' and relation == 'missing'
                and target in {'carrier_remittance', 'bank', 'books'} and step.actual_vnd in (0, None)):
            return against
        if (ref not in step.source_refs or step.status != 'diverged' or step.expected_vnd is None
                or step.actual_vnd is None or step.actual_vnd == step.expected_vnd):
            continue
        if field != 'amount_vnd' or relation != 'eq':
            continue
        if (step.source_refs == [ref] and step.actual_vnd == item['value']
                or record.get('line_type') == 'penalty' and step.actual_vnd - step.expected_vnd == item['value']):
            return against
    return None


def _questions(base: InvestigationReport, payload: list[dict], tools: InvestigationTools) -> list[dict]:
    """The model can clarify an open question. It cannot invent one from an arbitrary null."""
    hints = {(gap['ref'], gap['field']): gap for gap in payload}
    result = []
    for question in base.trace['question_gaps']:
        ref, field = question['ref'], question['field']
        hint = hints.get((ref, field))
        fields = tools.allowed_records.get(ref, {})
        row = dict(question)
        wording = hint['what'].strip().casefold() if hint else ''
        if (hint and hint['holder'] == question['holder'] and field in fields and fields[field] is None
                and field == 'remitted_at' and wording.endswith('?')
                and any(word in wording for word in ('ngày', 'thời điểm', 'khi nào'))
                and any(word in wording for word in ('chuyển', 'nộp'))):
            row['ai_what'] = hint['what']
        result.append(row)
    return result


def _missing_data(base: InvestigationReport, payload: list[dict], tools: InvestigationTools) -> list[dict]:
    """Describe a documented gap once. Only outstanding engine tasks may add other null fields."""
    missing = list(base.missing_data)
    if tools.scope.case.money_state == 'in_transit':
        return missing
    unresolved = {ref for task in tools.scope.tasks for ref in (task.target, *task.candidates)}
    known = {(q['ref'], q['field']) for q in base.trace['question_gaps']}
    for gap in payload:
        ref, field = gap['ref'], gap['field']
        fields = tools.allowed_records.get(ref, {})
        if (ref in unresolved and ref in tools.scope.records and (ref, field) not in known
                and field in fields and fields[field] is None):
            missing.append(dict(what=f'Chứng từ {ref} chưa có thông tin {field}.', holder=gap['holder']))
            known.add((ref, field))
    return missing


def checked_report(base: InvestigationReport, payload: dict, tools: InvestigationTools,
                   model: str | None) -> InvestigationReport:
    """Keep validated claims and grounded prose; drop all prose when engine facts were tampered with."""
    case = tools.scope.case
    facts = _facts(base, tools)
    guard = dict(in_transit=case.money_state == 'in_transit', settled=case.money_state == 'received')
    narrative = {}
    refs = list(tools.scope.records)
    refs.extend(row.expected.contract_id for row in tools.scope.orders)
    refs.extend(record.get('provider_txn_id') for record in tools.scope.records.values())
    refs.extend(ref for step in tools.scope.trace for ref in step.source_refs)

    def prose(text: str | None, fallback: str, slot: str) -> str:
        if not text:
            return fallback
        issue = narrative_issue(text, facts, **guard) or case_wording_issue(
            text, tools.scope.trace, refs, overdue_cod=case.primary_code == 'COD_NOT_REMITTED'
            and any(row.expected.due_with_grace for row in tools.scope.orders))
        narrative[slot] = issue or 'ai'
        return fallback if issue else group_money(text.strip())

    candidates, targets, rejected, simulated, quotes = [], {}, [], 0, []
    for item in payload['claims']:
        claim = Claim.from_dict({key: item[key] for key in ('statement', 'ref', 'field', 'relation', 'value', 'stance')})
        if claim.relation in {'present', 'missing'}:
            claim = replace(claim, value=None)
        if claim.ref.startswith(SIMULATION_REF):
            rejected.append({'claim': claim.to_dict(), 'reason': 'simulation_is_not_evidence'})
            simulated += 1
            continue
        if claim.stance == 'contradicting':
            target = _against(item, tools)
            if target is None:
                rejected.append({'claim': claim.to_dict(), 'reason': 'no_validated_conflicting_proposition'})
                if claim.field == TEXT_FIELD:
                    quotes.append(claim)   # the objection falls, the words it copied may still show which order is meant
                continue
            targets[claim] = target
        candidates.append(claim)
    allowed = {ref: {key: value for key, value in fields.items() if value != REDACTED}
               for ref, fields in tools.allowed_records.items()}
    accepted, invalid = validate_claims(candidates, allowed)
    rejected.extend(invalid)
    copied, _ = validate_claims(quotes, allowed)
    tampered = []
    if 'amount_at_stake_vnd' in payload and not validate_amounts(
            {'amount_at_stake_vnd': payload['amount_at_stake_vnd']},
            {'amount_at_stake_vnd': base.amount_at_stake_vnd}):
        tampered.append({'field': 'amount_at_stake_vnd', 'reason': 'engine_amount_mismatch'})
    if 'cause_status' in payload and payload['cause_status'] != base.cause_status:
        tampered.append({'field': 'cause_status', 'reason': 'engine_status_mismatch'})
    if 'cause_codes' in payload and payload['cause_codes'] != base.cause_codes:
        tampered.append({'field': 'cause_codes', 'reason': 'engine_codes_mismatch'})
    rejected.extend(tampered)
    if not accepted:
        return replace(base, rejected_claims=rejected, model=model,
                       trace={**base.trace, 'stop_reason': 'no_valid_claims'})

    # Prose is trusted only when the model left engine facts alone and most of its evidence checked out.
    # A refuted objection usually carries the explanation written around it, so the prose goes with it.
    trusted = not tampered and not any(
        row.get('claim', {}).get('stance') == 'contradicting' for row in rejected
    ) and len(invalid) + simulated <= max(1, len(accepted) // 3)
    # Several individually true amounts coexist here. The engine's own account of them always comes first;
    # what the investigator adds follows it and never replaces it. A partly paid refund stays engine-only:
    # true amounts with swapped roles would invite paying the customer twice.
    sensitive_review = any(row['kind'] != 'refund' or row['receipts']
                           for row in base.trace['counterevidence'])
    if sensitive_review:
        narrative['decision'] = 'engine_review_facts_first'
    objected = any(row['kind'] in ('human_objection', 'unverified_refund', 'refund') and (row['kind'] != 'refund' or row['receipts'])
                   for row in base.trace['counterevidence'])
    penalty = any(row['kind'] == 'penalty' for row in base.trace['counterevidence'])
    shown = []
    for claim in dict.fromkeys(accepted):
        text = prose(claim.statement if trusted and not objected and claim not in targets else None,
                     _statement(claim), f'claim:{claim.ref}:{claim.field}')
        if claim in targets:
            label = 'nhận định' if targets[claim]['kind'] == 'engine_cause' else 'bước kỳ vọng'
            text = f"{text} (mâu thuẫn với {label} {targets[claim]['target']})"
        shown.append(replace(claim, statement=text))

    knowledge = sorted({tools.knowledge_refs[key] for key in payload.get('knowledge_used', [])
                        if key in tools.knowledge_refs})
    similar = [tools.similar_cases[key] for key in dict.fromkeys(payload.get('similar_cases', []))
               if key in tools.similar_cases]
    checked_refs = {claim.ref for claim in accepted}
    assessment = payload.get('ai_assessment', 'insufficient') if trusted else 'insufficient'
    # A trial may sit beside checked records, never in their place.
    cited = [{**item, 'refs': [ref for ref in item['refs'] if not ref.startswith(SIMULATION_REF)]}
             for item in payload.get('proposed_hypotheses', [])]
    hypotheses = [{**item, 'statement': prose(item['statement'], f"Kiểm tra khả năng {item['code']} dựa trên các hồ sơ liên kết.",
                                              f"hypothesis:{item['code']}")}
                  for item in cited
                  if trusted and not objected and item['code'] in tools.policy.root_causes and item['refs']
                  and set(item['refs']) <= checked_refs]
    conflicts = [dict(ref=claim.ref, field=claim.field, against=targets[claim])
                 for claim in dict.fromkeys(accepted) if claim in targets]
    disputes_cause = any(row['against']['kind'] == 'engine_cause' for row in conflicts)
    if assessment == 'alternative_suspected' and not (disputes_cause or (hypotheses and (knowledge or similar))):
        assessment = 'insufficient'
    links, bad_links = checked_links(payload.get('proposed_links', []) if not tampered else [],
                                     tools.scope, quoted((*accepted, *copied)))
    if links and assessment == 'insufficient':
        assessment = 'alternative_suspected'
    questions = _questions(base, payload.get('questions_for_accountant', []) if trusted else [], tools)
    missing = _missing_data(base, payload.get('missing_data', []) if trusted else [], tools)
    for gap in questions:
        gap['what'] = prose(gap.pop('ai_what', None), gap['what'], f"question:{gap['ref']}:{gap['field']}")
    explanation = dict(base.explanation)
    recheck = any(row['against'] == {'kind': 'engine_cause', 'target': 'DUPLICATE_CAPTURE'} and row['field'] == 'status'
                  for row in conflicts)
    if recheck:
        warning = 'Giao dịch đã tính vào tổng thu báo thất bại. Cần đối chiếu lại với cổng trước khi hoàn tiền.'
        explanation = {audience: warning for audience in explanation}
        assessment = 'alternative_suspected'
    # An open match is already undecided in the engine, so prose about it cannot overturn a finding.
    decided = any(row['ref'] not in tools.scope.open_matches[0] and row['field'] != TEXT_FIELD for row in conflicts)
    ai_explanation = payload.get('explanation') if trusted and not objected and not decided else None
    for audience in ('accountant', 'owner'):
        if ai_explanation and audience in explanation:
            added = ai_explanation.get(audience)
            if penalty and added and unsupported_penalty_claim(added):
                narrative[f'explanation:{audience}'] = 'unsupported_penalty_claim'
                continue
            added = prose(added, '' if sensitive_review else explanation[audience], f'explanation:{audience}')
            explanation[audience] = f'{explanation[audience]} {added}'.strip() if sensitive_review else added
    used_prose = any(narrative.get(f'explanation:{a}') == 'ai' for a in ('accountant', 'owner'))
    no_new = base.cause_status == 'verified' and not (links or conflicts or questions or missing or hypotheses or sensitive_review)
    if no_new and not used_prose:
        for audience, text in explanation.items():
            if 'AI không có thêm phát hiện.' not in text:
                explanation[audience] = text + ' AI không có thêm phát hiện.'
    elif links:
        # The rule text says the AI found nothing more. It must not stand next to a match the AI proposes.
        explanation = {audience: text.replace('AI không có thêm phát hiện.', 'AI đề xuất một cách ghép tiền, chờ kế toán xác nhận.')
                       for audience, text in explanation.items()}
    return replace(base, source='ai', model=model, claims=shown, rejected_claims=rejected,
                   ai_assessment=assessment, explanation=explanation, missing_data=missing,
                   knowledge_used=knowledge, similar_cases=similar, questions_for_accountant=[gap['what'] for gap in questions],
                   proposed_hypotheses=hypotheses,
                   trace={**base.trace, 'question_gaps': questions, 'checked_conflicts': conflicts, 'narrative': narrative,
                          'recheck_before_refund': recheck, 'proposed_links': links, 'rejected_links': bad_links})
