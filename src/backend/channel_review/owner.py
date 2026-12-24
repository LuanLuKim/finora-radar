"""Owner-confirmed constraints and the owner-facing projection of a channel review."""
import re

from backend.common.canonical import digest
from backend.shared_state.zones import VersionConflict, ZoneStore

from .rules import DECISIONS, GOALS

_BOOLEANS = frozenset({"allow_process_changes", "allow_provider_change", "allow_new_channel",
                      "allow_drop", "replacement_confirmed"})
# Stored identity of the owner's answers. It predates the package name.
CONTEXT_KIND = "PreventionContext"
CONTEXT_KEY = "owner"


def context_entry(store: ZoneStore, merchant_id: str) -> dict | None:
    return (store.get_entry("Z7a", CONTEXT_KIND, merchant_id, CONTEXT_KEY)
            or store.get_entry("Z7a", "OptimizationContext", merchant_id, CONTEXT_KEY))


def owner_context(store: ZoneStore, merchant_id: str) -> dict:
    entry = context_entry(store, merchant_id)
    return entry["payload"] if entry else {}


def validate_owner_context(answers: dict[str, dict]) -> dict:
    if not isinstance(answers, dict):
        raise ValueError("answers must map channels to their confirmed answers")
    patches = {}
    for channel, patch in answers.items():
        if not isinstance(channel, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,29}", channel):
            raise ValueError("invalid channel code")
        if not isinstance(patch, dict) or set(patch) - (_BOOLEANS | {"goal", "rejected_decisions", "economics"}):
            raise ValueError("unknown owner context field")
        if "economics" in patch:
            values = patch["economics"]
            amounts = {"switching_cost_vnd", "incremental_margin_vnd", "added_cost_vnd",
                       "avoidable_cost_vnd", "lost_margin_and_exit_cost_vnd"}
            checks = {"equivalent_service", "unmet_demand_confirmed", "exit_clear"}
            if (not isinstance(values, dict) or set(values) - amounts - checks - {"release_id"}
                    or not isinstance(values.get("release_id"), str)
                    or not re.fullmatch(r"REL-[a-f0-9]{24}", values["release_id"])
                    or any(type(values[k]) is not int or not 0 <= values[k] < 10**15 for k in amounts & values.keys())
                    or any(type(values[k]) is not bool for k in checks & values.keys())):
                raise ValueError("invalid release-bound channel economics")
        if "goal" in patch and patch["goal"] not in GOALS + (None,):
            raise ValueError("invalid channel goal")
        if any(type(patch[key]) is not bool for key in patch.keys() & _BOOLEANS):
            raise ValueError("owner constraints must be boolean")
        normalized = dict(patch)
        if "rejected_decisions" in patch:
            rejected = patch["rejected_decisions"]
            if not isinstance(rejected, list) or any(item not in DECISIONS for item in rejected):
                raise ValueError("invalid rejected decision")
            normalized["rejected_decisions"] = sorted(set(rejected))
        if normalized:
            patches[channel] = normalized
    return patches


def apply_owner_context(store: ZoneStore, merchant_id: str, answers: dict[str, dict]) -> dict:
    """Apply a structured channel patch after P2 authorizes the owner command."""
    patches = validate_owner_context(answers)
    for _attempt in range(3):
        entry = context_entry(store, merchant_id)
        before = entry["payload"] if entry else {}
        updated = {**before, **{channel: {**before.get(channel, {}), **patch} for channel, patch in patches.items()}}
        if updated == before:
            return updated
        try:
            store.put("Z7a", CONTEXT_KIND, merchant_id, CONTEXT_KEY, updated, "channel_review",
                      expected_version=entry["version"] if entry and entry["kind"] == CONTEXT_KIND else 0)
            return updated
        except VersionConflict:
            continue
    raise VersionConflict("owner context changed during update")


def review_tasks(row, settings):
    """Order work by the owner's goal and observations, independent of the recommended option."""
    tasks = []
    for segment in row.get('segments', ()):
        if segment['channel'] != row['channel']:
            continue
        partner, method = segment['partner'], segment['method']
        metrics = segment['metrics']
        signal = segment.get('signal') or {}
        short = metrics.get('open_shortfall_vnd', {}).get('value')
        if short and short > 0:
            repeated = signal.get('dimension') == 'merchant_cash_shortfall' and signal.get('amount_vnd') == short
            tasks.append(dict(kind='shortfall', partner=partner, method=method, amount_vnd=short,
                              total=metrics['order_count']['value'], action='Khoản còn thiếu', recurring=repeated,
                              batch_ids=signal.get('batch_ids', []) if repeated else [],
                              affected=sum(segment.get('shortfall_ageing_counts', {}).values()) or None))
        if signal.get('dimension') in ('accounting_adjustment', 'unapplied'):
            tasks.append(dict(kind=signal['dimension'], partner=partner, method=method,
                              amount_vnd=signal['amount_vnd'], recurring=True,
                              action='Sai lệch sổ sách' if signal['dimension'] == 'accounting_adjustment' else 'Tiền chưa phân bổ',
                              batch_ids=signal.get('batch_ids', []), affected=signal['affected'], total=signal['total']))
    books_first = settings.get('goal') == 'reconciliation'
    for task in tasks:
        task.update(channel=row['channel'])
        task['task_id'] = digest([row['channel'], task['kind'], task['method'], task['partner']])[:24]
    return sorted(tasks, key=lambda task: (not task['recurring'] if books_first else task['kind'] != 'shortfall',
                                            -task['amount_vnd'], task['method'], task['partner']))


def plan_task(row):
    """Turn the recommendation into a review request, never permission to execute it."""
    focus, keep = row['focus_segment'], row.get('keep_review')
    action = (row.get('plan') or {}).get('accountant') or keep['action']
    return dict(channel=row['channel'], kind='plan', method=focus['method'], partner=focus['partner'],
                decision=row['decision'], action=action,
                task_id=digest([row['channel'], 'plan'])[:24])


def verified_plan(row, *, include_accountant=False):
    """The rule-based plan for this exact selection. Accounting steps stay out of the owner view."""
    plan = row.get('plan')
    return {k: v for k, v in plan.items() if include_accountant or k != 'accountant'} if plan else None


def display_fields(row, *, include_accountant=False):
    """One projection for the owner and accountant APIs."""
    return dict(source=row['source'], rule_version=row['rule_version'], decision=row['decision'],
                channel_decision=row['channel_decision'], rationale=row['rationale'],
                approved_rationale=row['rationale'] if row['decision'] else None,
                verified_plan=verified_plan(row, include_accountant=include_accountant),
                keep_review=row['keep_review'], vpbank_note=row['vpbank_note'],
                questions_for_owner=row['questions'])


def issue_plans(row, *, include_accountant=False):
    """Multiple cause-specific cards can share a channel, but never a verdict."""
    return [dict(channel=issue['channel'], decision=issue['decision'], source=issue['source'],
                 rule_version=issue['rule_version'], focus_segment=issue['focus_segment'],
                 process_trial={k: v for k, v in issue['process_trial'].items() if k not in ('order_refs', 'batch_ids')},
                 verified_plan=verified_plan(issue, include_accountant=include_accountant),
                 approved_rationale=issue['rationale'], stale=False)
            for issue in [row, *row['related_issues']] if issue['decision'] == 'process_change']
