"""Merchant-scoped channel metrics and the rule-based review of each channel."""
from copy import deepcopy
from pathlib import Path

from backend.common.canonical import digest, to_plain
from backend.contracts.cases import BOOKS_CODES
from backend.financial_intelligence.context import EvaluationContext
from backend.financial_intelligence.model import FinancialStateRelease
from backend.governance.evidence import human_review
from backend.policy_catalog.vpbank import future_qr_reference, load_vpbank_profiles, service_reference
from backend.shared_state.locking import merchant_lock
from backend.shared_state.zones import ZoneStore

from . import templates
from .artifacts import publish
from .economics import alternatives, best_switch, fee_comparisons
from .owner import CONTEXT_KEY, CONTEXT_KIND, context_entry
from .rules import RULE_VERSION, candidates, decide, group_segments, process_segment, weak_point
from .signals import attach_signals, channel_summary, trial
from .simulation import simulate
from .vpbank import comparison, focused_comparison, product_fit


def channel_metrics(ctx: EvaluationContext, release: FinancialStateRelease) -> dict:
    """Read the C02 baseline bound to this evaluation context."""
    if release.merchant_id != ctx.merchant_id:
        raise PermissionError("release belongs to another merchant")
    if (release.input_versions.get("snapshot_digest") != ctx.snapshot.snapshot_digest
            or release.input_versions.get("policy_id") != ctx.policy.policy_id
            or release.as_of != ctx.as_of.isoformat()):
        raise ValueError("release does not match the evaluation context")
    baseline = release.metrics.get("channel_baseline")
    if baseline is None:
        raise ValueError("release predates the channel baseline")
    return dict(merchant_id=release.merchant_id, release_id=release.release_id, as_of=release.as_of,
                coverage=deepcopy(release.coverage), **deepcopy(baseline))


def _drop_disputed(store, mid, segments):
    """An objection must be resolved before attributing a recurring cause."""
    def disputed(signal):
        keys = [f"BOOKS-{signal['code']}"] if signal['code'] in BOOKS_CODES else signal['order_refs']
        return any(human_review(store, mid, key).get('status') in ('disputed', 'reported_remittance') for key in keys)

    for segment in segments:
        segment['signals'] = [signal for signal in segment['signals'] if not disputed(signal)]
        segment.pop('signal', None)
        if segment['signals']:
            segment['signal'] = segment['signals'][0]


def _scope(segment):
    return dict(method=segment['method'], partner=segment['partner'])


def _plan(segment, copy, comparisons, profiles, summary, *, code=None, switch=None):
    channel, scope = segment['channel'], _scope(segment)
    note = templates.vpbank_note(segment, focused_comparison(comparisons, channel, scope),
                                 service_reference(channel, segment['method'], profiles=profiles), code)
    plan = dict(channel=channel, **scope, code=code, **copy, vpbank=note)
    if reference := future_qr_reference(channel, segment['method'], profiles=profiles):
        plan['vpbank_reference'] = {k: reference[k] for k in ('product', 'source', 'as_of', 'fit', 'alternative_method')}
    if switch:
        fee = next((row for row in fee_comparisons(summary, scope).values()
                    if row['to_partner'] == switch['to_partner']), None)
        if fee:
            plan['fee_comparison'] = fee
    return plan


def _review(release, channel, segments, context, window, profiles):
    """One channel from checked figures only. The same inputs always give the same row."""
    scenarios = alternatives(segments, context, release.release_id)
    options = candidates(segments, context, scenarios=scenarios)
    summary = channel_summary(segments)
    row = dict(merchant_id=release.merchant_id, release_id=release.release_id, channel=channel, source='rules',
               rule_version=RULE_VERSION, valid_actions=options, alternatives=scenarios, segments=segments,
               channel_summary=summary, window=window)
    decision = decide(options, scenarios)
    if decision is None:
        return dict(row, status='blocked', decision=None, channel_decision=None, focus_segment=None, metrics={},
                    scenarios=[], process_trial=None, plan=None, keep_review=None, vpbank_note=None,
                    vpbank_alternative=None, vpbank_comparisons=[], questions=[], related_issues=[],
                    rationale='Bạn đã loại mọi phương án của kênh này. Hãy nới một giới hạn để xem lại đề xuất.')

    process_allowed = 'process_change' in options
    # Without permission to change the process, a recurring cause is only an item to clear, not a plan.
    kind, weak, value = weak_point(segments if process_allowed else
                                   [{k: v for k, v in s.items() if k != 'signal'} for s in segments])
    recurring, switch = process_segment(segments), best_switch(segments)
    focus = (recurring if decision == 'process_change' else weak if decision == 'keep' else
             next(s for s in segments if _scope(s) == dict(method=switch['method'], partner=switch['from_partner']))
             if decision == 'change_provider' else segments[0])
    comparisons = [found for s in [focus, *(s for s in segments if _scope(s) != _scope(focus))]
                   if (found := comparison(s, decision, profiles.get(product_fit(channel, s['method'])[0]),
                                           peers=segments))]

    def process(segment, signal):
        return _plan(segment, templates.process_plan(segment, signal), comparisons, profiles, summary,
                     code=signal['code'])

    def pinned(segment, signal, recommended):
        return dict(trial(signal), **_scope(segment), recommended=recommended)

    plan = process_trial = keep = None
    if decision == 'process_change':
        plan = process(recurring, recurring['signal'])
        process_trial = pinned(recurring, recurring['signal'], True)
    elif decision != 'keep':
        scenario = next(s for s in scenarios if s['decision'] == decision)
        plan = _plan(focus, templates.change_plan(segments, scenario), comparisons, profiles, summary,
                     switch=switch if decision == 'change_provider' else None)
    if decision in ('keep', 'process_change'):
        # A trial of the recurring cause needs its own cohort to settle too.
        dates = [s.get('review_on') for s in (weak, focus)]
        short = max(segments, key=lambda s: s['metrics']['open_shortfall_vnd']['value'] or 0)
        keep = dict(templates.keep_review(kind, weak, value, max(dates) if all(dates) else None,
                                          short if short['metrics']['open_shortfall_vnd']['value'] else None),
                    **_scope(weak))
    related = [dict(channel=channel, release_id=release.release_id, decision='process_change', source='rules',
                    rule_version=RULE_VERSION, focus_segment=_scope(s), process_trial=pinned(s, signal, True),
                    rationale=templates.issue_reason(s, signal), plan=process(s, signal))
               for s in segments for signal in s.get('signals', ()) if process_allowed
               and not (decision == 'process_change' and s is recurring and signal is s['signals'][0])]
    alternative = focused_comparison(comparisons, channel, _scope(focus))
    note = plan['vpbank'] if plan else templates.vpbank_note(
        focus, alternative, service_reference(channel, focus['method'], profiles=profiles))
    return dict(row, status='advisory', decision=decision,
                channel_decision='keep' if decision == 'process_change' else decision,
                focus_segment=_scope(focus), metrics=focus['metrics'],
                scenarios=simulate(focus['metrics'], window['calendar_days']),
                rationale=templates.rationale(decision, scenarios, context, focus),
                process_trial=process_trial, plan=plan, keep_review=keep, vpbank_note=note,
                vpbank_alternative=alternative, vpbank_comparisons=comparisons,
                questions=templates.owner_questions(scenarios, context, focus, alternative),
                related_issues=related)


def recommend(store: ZoneStore, ctx: EvaluationContext, release: FinancialStateRelease, *,
              dataset: str | Path | None = None) -> list[dict]:
    """Review every channel of one checked release. Cheap enough to recompute on each read."""
    baseline = channel_metrics(ctx, release)
    if not release.may_activate or release.integrity.get("status") != "passed":
        raise ValueError("only current, integrity-checked releases support recommendations")
    try:
        profiles = load_vpbank_profiles(dataset)
    except (OSError, ValueError):
        profiles = {}
    mid, segments = ctx.merchant_id, baseline['segments']
    attach_signals(ctx, release, segments)
    with merchant_lock(mid):
        store.require_active_release(mid, release.release_id)
        _drop_disputed(store, mid, segments)
        state = context_entry(store, mid)
        context = state['payload'] if state else {}
        rows = to_plain([_review(release, channel, group, context.get(channel, {}), baseline['window'], profiles)
                         for channel, group in group_segments(segments).items()])
        publish(store, mid, release.release_id, digest([RULE_VERSION, rows]), rows,
                context_guard=dict(zone='Z7a', kind=CONTEXT_KIND, key=CONTEXT_KEY,
                                   version=state['version'] if state and state['kind'] == CONTEXT_KIND else 0))
    return rows
