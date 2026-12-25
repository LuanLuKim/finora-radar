"""Case-bound report generation, durable cache, and precomputation."""
from __future__ import annotations

from datetime import date, datetime, timezone
from functools import lru_cache
from uuid import uuid4

from backend.agents.cache import cache_key
from backend.agents.llm import AiMode, LLM, OpenAICompatibleLLM, ai_mode
from backend.agents.prompts import load_prompt
from backend.common.canonical import digest, to_plain
from backend.contracts.models import InvestigationReport
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease
from backend.governance import agreements, evidence
from backend.governance.output_guard import guard_version
from backend.shared_state.zones import ZoneStore

from backend.policy_engine import service as policy_engine
from backend.policy_engine.projections import investigation_view, investigation_playbook as _playbook
from . import double_charge
from .agent import EVIDENCE_PROFILE, investigate
from .grounds import GROUNDS_VERSION
from .missing_rows import MISSING_VERSION
from .near_codes import NEAR_VERSION
from .scope import CaseScope
from .settle import SETTLE_VERSION, settling
from .recheck import RECHECK_VERSION
from .surplus import SURPLUS_VERSION
from .timing import TIMING_VERSION
from .simulation import TRIAL_VERSION
from .tools import MAX_TOOL_CALLS, InvestigationTools, KnowledgeReads, snapshot_pii
from .ways import WAYS_VERSION


REPORT_KIND = 'InvestigationReport'
MAX_LESSONS = 200
AsOf = date | datetime | str


def get_report(store: ZoneStore, merchant_id: str, case_key: str) -> InvestigationReport | None:
    """Read the current normal-mode report; no model is called. Older reports stay in the case history."""
    payload = store.get('Z4a', REPORT_KIND, merchant_id, case_key)
    if payload:
        if not store.is_active_release(merchant_id, payload['release_id']):
            return None  # The case reopened or its evidence changed: investigate the new version.
        binding = payload['trace'].get('review_binding', {})
        if (evidence.stale(store, merchant_id, dict(binding, case_key=case_key))
                or agreements.stale(store, merchant_id, binding)):
            return None
    return InvestigationReport.from_dict(payload) if payload is not None else None


def _knowledge_reads(store: ZoneStore, scope: CaseScope, as_of: AsOf, ctx: EvaluationContext,
                     release: FinancialStateRelease, llm: LLM | None = None, mode: str = 'off') -> KnowledgeReads:
    from backend.knowledge.api import case_subject, current_knowledge, find_similar_cases, list_alerts, proven_ways
    from backend.knowledge.digest import memory_lines

    mid = scope.case.merchant_id
    bound = case_subject(ctx, release, scope.case.case_key)

    def search(subject: dict) -> list[dict]:
        if not bound or any(bound.get(name) != value for name, value in subject.items()):
            return []
        return current_knowledge(store, mid, bound, as_of, 5)

    @lru_cache(maxsize=1)
    def lessons() -> tuple[list[dict], int]:
        items = [item for item in current_knowledge(store, mid, bound, as_of, MAX_LESSONS) if item['tier'] == 'verified'] if bound else []
        versions = {item['item_id']: item['version'] for item in items}
        lines, more = memory_lines(store, mid, items, llm, mode)
        return [{**row, 'ids': {key: versions[key] for key in row['ids']}} for row in lines], more

    return KnowledgeReads(search,
                          lambda: find_similar_cases(store, mid, scope.case, as_of, 5),
                          lambda: [row for row in list_alerts(store, mid, as_of)
                                   if row.merchant_id == mid and scope.case.case_key in row.case_keys],
                          lessons,
                          # A review is dated by the clock, not by the data close, so it is read as of now.
                          lambda: proven_ways(store, mid, datetime.now(timezone.utc), scope.codes))


def _knowledge_version(store: ZoneStore, merchant_id: str) -> str:
    entries = [entry for kind in ('item', 'release_view', 'negative_transfer')
               for entry in store.list('Z11', kind, merchant_id)]
    entries.extend(store.list('Z9', 'contract_amendment', merchant_id))
    return digest(['scoped-context-v3', sorted((item['kind'], item['key'], item['version'], item['digest'])
                                               for item in entries)])


def run_investigation(store: ZoneStore, ctx: EvaluationContext, release: FinancialStateRelease, case_key: str,
                      llm: LLM | None, as_of: AsOf, *, mode: AiMode | str | None = None,
                      force: bool = False, use_knowledge: bool = True, use_wording: bool = True) -> InvestigationReport:
    """Publish one C03 report for a trusted, pinned C02 release."""
    scope = CaseScope(ctx, release, case_key)
    prompt = load_prompt('investigation', 12)
    mid = scope.case.merchant_id
    policy = policy_engine.test_hypothesis(store, ctx, release, case_key)
    scope.review_binding = dict(policy['binding'],
                                human_review=evidence.human_review(store, mid, case_key), case_key=case_key)
    scope.policy_paths = policy['review_paths']
    scope.check_hypotheses(policy['hypothesis_tests'], ctx.as_of)
    ablation = mode == 'fallback'
    if ablation:
        mode = 'off'
    elif mode is None:
        mode = 'live' if llm is not None else ai_mode()
    if mode not in ('off', 'live', 'cached'):
        raise ValueError('invalid investigation mode')
    requested_mode = mode
    if mode != 'off' and llm is None:
        try:
            llm = OpenAICompatibleLLM.from_env()
        except (ValueError, OSError):
            mode = 'off'
    model = llm.model if llm is not None and mode != 'off' else 'none'
    knowledge_version = _knowledge_version(store, mid) if use_knowledge else 'unavailable'
    case_version = digest([mid, case_key, release.release_id, sorted((item.finding_key, item.version)
                           for item in scope.findings), to_plain(as_of)])
    policy_version = digest([ctx.policy.policy_id, [_playbook(code) for code in scope.codes],
                             guard_version(), 'counterevidence-v4', 'briefing-v4', use_wording, 'amount-roles-v2', TRIAL_VERSION, WAYS_VERSION, SETTLE_VERSION, GROUNDS_VERSION, MISSING_VERSION, NEAR_VERSION, SURPLUS_VERSION, TIMING_VERSION, RECHECK_VERSION, MAX_TOOL_CALLS,
                             scope.review_binding])
    if scope.hypothesis_tests:
        policy_version = digest([policy_version, scope.hypothesis_tests])
    if model == 'cx/gpt-6.1-terra' or getattr(llm, 'reads_case_file', False):
        policy_version = digest([policy_version, EVIDENCE_PROFILE])
    notes = double_charge.letters(store, mid, case_key) if use_wording and not ablation and double_charge.trigger(scope) else None
    if notes is not None:
        policy_version = digest([policy_version, double_charge.DOUBLE_VERSION, [row['letter'] for row in notes]])
    key = cache_key(prompt.agent, case_version, knowledge_version, policy_version, prompt.prompt_version, model)
    artifact_key = case_key if not ablation else f'{case_key}/fallback'
    current = store.get_entry('Z4a', REPORT_KIND, mid, artifact_key)
    if current is not None and not force and (requested_mode != 'live' or ablation):
        report = InvestigationReport.from_dict(current['payload'])
        stable_fallback = report.trace.get('stop_reason') in ('disabled', 'ablation', 'no_valid_claims')
        if report.cache_key == key and (report.source == 'ai' or stable_fallback):
            return report
    reads = _knowledge_reads(store, scope, as_of, ctx, release, llm, mode) if use_knowledge else KnowledgeReads(
        lambda subject: [], lambda: [], lambda: [])
    private = snapshot_pii(scope, ctx.snapshot)
    if notes is not None:
        # Before the agent starts, so it reads the checked answer instead of guessing one.
        scope.double_charge = double_charge.check(scope, notes, llm=llm, mode=mode, known=private)
    tools = InvestigationTools(scope, investigation_view(ctx, scope), reads, _playbook, private)
    if mode != 'off' and use_wording:
        scope.widen()
    report = investigate(tools, prompt, f'INV-{uuid4().hex}', key, llm, mode, force_fallback=ablation,
                         wording=use_wording)
    if use_wording and not ablation:
        # Code, not the model: which other ways fit the same money, and which record would tell them apart.
        scope.widen()
        if choice := settling(scope, report.trace.get('proposed_links', ())):
            report.trace['settling'] = choice
    if scope.double_charge:
        report = double_charge.add_to(report, scope.double_charge)
    if policy['guidance']:
        # Local evidence reminders never become model input, findings or financial facts.
        report.trace['policy_evidence'] = policy['guidance']
    with store.transaction(mid):
        agreements.require_current(store, mid, scope.review_binding)
        store.put('Z4a', REPORT_KIND, mid, artifact_key, report.to_dict(), 'investigation',
                  current['version'] if current is not None else 0)
        if not ablation:
            store.emit('InvestigationCompleted', mid, [case_key, report.report_id], {
                'case_key': case_key, 'report_id': report.report_id, 'release_id': release.release_id,
                'proposed_hypotheses': report.proposed_hypotheses,
            })
    return report
