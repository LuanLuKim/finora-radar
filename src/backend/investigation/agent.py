"""Run bounded C03 reasoning over the case evidence gateway."""
from __future__ import annotations

from dataclasses import replace
import json

from backend.agents.llm import AiMode, LLM
from backend.agents.pii import REDACTED, mask_pii
from backend.agents.prompts import Prompt
from backend.agents.runner import _tool_response, run_agent
from backend.contracts.models import InvestigationReport
from backend.governance.output_guard import review_output

from .briefing import briefing
from .commands import without_commands
from .case_file import TEXT_FIELD, legend
from .double_charge import brief
from .grounds import without_coincidences
from .fallback import fallback_report
from .recheck import hypotheses, rest_hypotheses, signs, singled_out
from .simulation import compact
from .timing import HOW_TO_READ, timing
from .tools import RECORD_FIELDS, InvestigationTools
from .links import REFUTED
from .validate import SCHEMA, checked_report
from .ways import plans_for_case


EVIDENCE_PROFILE = 'case-file-v2'
LEFT_OPEN = ('You left this money open, yet only one reconciled way pays the orders the credit names or almost spells out: {}. Propose every pair of '
             'that way, or keep it open and quote the words that say the money is for something else.')

def _first_reads(tools, *, wording: bool):
    """Hand over the timeline and the case file. Discard the entire gateway if they cannot be sent."""
    scope = tools.scope
    candidate = replace(tools)
    trace, records = candidate.prefetch()
    try:
        mid, args = scope.case.merchant_id, {'case_key': scope.case.case_key}
        reads = dict(read_trace=_tool_response(trace, args, mid), case_file=_tool_response(records, args, mid))
        if not wording:
            for ref, row in reads['case_file'].items():
                for name in (TEXT_FIELD, 'person'):
                    row.pop(name, None)
                    candidate.allowed_records[ref].pop(name, None)
        if len(json.dumps(reads, ensure_ascii=False).encode()) > 36000:
            return tools, {}
    except (PermissionError, ValueError, TypeError):
        return tools, {}
    for call in candidate.calls:
        call['prefetched'] = True
    initial = {'tool_results': reads,
               'instructions': 'These are completed, masked tool reads. Use these refs directly. '
                   'Check counterevidence. Only call tools for additional evidence if needed.'}
    return candidate, initial


def _reasons(report, known) -> list[dict]:
    """The claims behind the conclusion. One that looks personal is left out, so it cannot stop the whole review."""
    # The relation travels with the value: "delivered before 10:51" without "before" reads as a wrong delivery time.
    rows = [dict(statement=c.statement, record=c.ref, field=c.field, relation=c.relation, value=c.value, stance=c.stance)
            for c in report.claims]
    return [row for row in rows if REDACTED not in json.dumps(mask_pii(row, known_values=known, authored='guard'), ensure_ascii=False)]


def investigate(tools: InvestigationTools, prompt: Prompt, report_id: str, key: str, llm: LLM | None,
                mode: AiMode, *, force_fallback: bool = False, retry: dict | None = None,
                wording: bool = True) -> InvestigationReport:
    """Run a candidate through C11 before constructing the report."""
    scope = tools.scope
    initial = {}
    if mode != 'off' and llm and (llm.model == 'cx/gpt-6.1-terra' or getattr(llm, 'reads_case_file', False)) and not force_fallback:
        tools, initial = _first_reads(tools, wording=wording)
    if mode != 'off' and (refs := scope.trial.refs()):
        initial['open_allocations'] = refs
    if mode != 'off' and wording and (clock := timing(scope)):
        initial['bill_and_money_times'] = dict(how_to_read=HOW_TO_READ, credits=clock)
    if mode != 'off' and wording and (ways := hypotheses(scope)):
        initial['hypotheses_reconciled'] = ways
    if mode != 'off' and wording and (spare := rest_hypotheses(scope)):
        initial['credits_that_bring_more'] = spare
    if mode != 'off' and scope.double_charge:
        initial['charged_twice_checked_by_code'] = brief(scope.double_charge)
    if mode != 'off':
        # Standing knowledge belongs to the instructions, not to the case data. The stored prompt file stays fixed.
        prompt = replace(prompt, system=prompt.system + briefing(tools))
    result = run_agent(prompt, merchant_id=scope.case.merchant_id, llm=llm, mode=mode,
                       context={**initial, 'case': scope.case.to_dict(), 'cause_codes': scope.codes,
                                'remaining_tool_calls': tools.remaining_calls,
                                'review_feedback': retry['reasons'] if retry else [],
                                'allowed_source_fields': RECORD_FIELDS,
                                'contract_ids': sorted({order.expected.contract_id for order in scope.orders
                                                        if order.expected.contract_id}),
                                'task_kinds': sorted({task.kind for task in scope.tasks})},
                       schema=SCHEMA, fallback=lambda reason: {}, tools=tools.definitions(),
                       known_pii=tools.sensitive)
    actual_calls = sum(not call.get('prefetched') for call in tools.calls)
    trace = {**result.trace, 'tools': [*tools.calls, *result.trace['tools'][actual_calls:]]}
    if tools.simulations:
        trace['simulations'] = {ref: compact(row) for ref, row in tools.simulations.items()}
    if retry:
        trace['previous_review'] = retry
    if tools.calls and tools.calls[-1]['status'] == 'tool_limit':
        trace['stop_reason'] = 'tool_limit'
    if force_fallback:
        trace['stop_reason'] = 'ablation'
    if initial.get('tool_results'):
        trace['people'] = legend(scope, scope.people)
    playbook = tools.playbook(scope.case.primary_code) or {}
    cause = tools.policy.root_causes.get(scope.case.primary_code)
    base = fallback_report(scope, report_id, prompt.prompt_version, key, trace, cause.name_vi if cause else None, playbook)
    if result.source != 'ai':
        return replace(base, model=result.model, trace={**trace, 'source': 'fallback'})
    report = checked_report(base, result.payload, tools, result.model)
    if getattr(llm, 'checks_commands', False) and report.trace.get('proposed_links'):
        report = without_commands(report, tools, llm)
        if report.trace.get('proposed_links'):
            report = without_coincidences(report, tools, llm)
    refused = report.trace.get('rejected_links', ())
    if report.source == 'ai' and refused and not report.trace.get('proposed_links') and not retry:
        # Its match failed a check code can run. Say which one and let it look for another explanation, once.
        found = dict(verdict='match_refuted', reasons=[f"{row['source']} -> {row['target']}: {REFUTED[row['reason']]}" for row in refused[:8]])
        second = investigate(replace(tools), prompt, report_id, key, llm, mode, retry=found, wording=wording)
        if second.source == 'ai':
            return second
    if (report.source == 'ai' and wording and not refused and not report.trace.get('proposed_links') and not retry
            and (way := singled_out(scope))):
        # Code sees one way only that pays the orders the credit names. Ask for the words against it, once.
        found = dict(verdict='left_open', reasons=[LEFT_OPEN.format(' + '.join(f'{source} -> {target}' for source, target in way))])
        second = investigate(replace(tools), prompt, report_id, key, llm, mode, retry=found, wording=wording)
        if second.source == 'ai':
            return second
    if report.source == 'ai':
        facts = dict(case={k: getattr(scope.case, k) for k in ('primary_code', 'cause_status', 'money_state',
                                                              'amount_at_stake_vnd')},
                     records={ref: row for ref, row in tools.allowed_records.items()
                              if not ref.startswith('contract:')})
        if tools.simulations:
            facts['simulations_not_evidence'] = [dict(outcome=row['outcome'], summary=row['summary'],
                                                      balances=row['after']) for row in tools.simulations.values()]
        # The reviewer needs the reasons, not only the conclusion: what was quoted, what the shop taught and what else fits.
        if wording and (lessons := [row['statement'] for row in tools.shop_memory()[0]]):
            facts['shop_conventions_confirmed_by_accountant'] = lessons
        if wording and (plans := plans_for_case(scope)):
            facts['every_way_the_money_fits'] = [dict(links=[f'{source} -> {target}' for source, target in sorted(plan)], **signs(scope, plan)) for plan in plans[:12]]
        if wording and (spare := rest_hypotheses(scope)):
            facts['credits_that_bring_more'] = spare
        if wording and (clock := timing(scope)):
            facts['minutes_from_bill_to_money'] = clock
        if scope.double_charge:
            facts['charged_twice_checked_by_code'] = brief(scope.double_charge)
        output = dict(explanation=report.explanation, assessment=report.ai_assessment,
                      reasoning=_reasons(report, tools.sensitive),
                      questions=report.questions_for_accountant,
                      hypotheses=report.proposed_hypotheses, missing=report.missing_data,
                      proposed_allocations=[dict(links=row['links'], status='proposal, not booked', because=row['support'])
                                            for row in report.trace.get('proposed_links', ())])
        if matches := report.trace.get('proposed_links'):
            facts['shop_reconciled_again_with_this_match'] = [row['checks']['recheck'] for row in matches]
        receipt = review_output('investigation', facts=facts, output=output, known=tools.sensitive)
        if receipt and receipt['blocking']:
            if receipt['verdict'] == 'review' and (not retry or retry['verdict'] in ('match_refuted', 'left_open')):
                # Fresh gateway: a correction must read and substantiate its own evidence.
                return investigate(replace(tools), prompt, report_id, key, llm, mode, retry=receipt, wording=wording)
            return replace(base, model=result.model, trace={**trace, 'source': 'fallback',
                           'stop_reason': 'decision_review_' + receipt['verdict'], 'decision_review': receipt})
        if receipt:
            report = replace(report, trace={**report.trace, 'decision_review': receipt})
    return replace(report, trace={**report.trace, 'source': report.source})
