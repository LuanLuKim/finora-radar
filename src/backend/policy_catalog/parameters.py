"""Versioned MVP assumptions and analytical thresholds, not approval rules."""
from types import MappingProxyType
from typing import TypedDict


class Parameter(TypedDict):
    value: int | float | bool | str
    rationale: str
    source: str


_P0 = 'docs/components/c12-policy-engine.md#tham-số'
_RECOVERY = 'docs/components/c12-policy-engine.md#playbook'


def _parameter(value: int | float | bool | str, rationale: str, source: str = _P0) -> Parameter:
    return {'value': value, 'rationale': rationale, 'source': source}


PARAMETERS = MappingProxyType({
    'recurring_min_cases': _parameter(2, 'Require independent cases sharing the same mechanism.'),
    'recurring_window_days': _parameter(30, 'Keep recurrence tied to a recent operating window.'),
    'concentration_min_n': _parameter(10, 'Suppress alerts on very small cohorts.'),
    'concentration_wilson_z': _parameter(1.96, 'Use the lower bound of a two-sided 95% Wilson interval.'),
    'concentration_rule': _parameter('wilson_lower_bound_gt_overall_rate', 'Require more than an elevated point estimate.'),
    'major_amount_vnd': _parameter(1_000_000, 'Flag material exposure for review, not approval.'),
    'major_includes_customer_money': _parameter(True, 'Prioritize customer money regardless of amount.'),
    'history_cutoff': _parameter('2026-10-31', 'Fix the observation cut so historical cohorts use no future evidence.'),
    'similar_case_k': _parameter(5, 'Cap the number of comparable cases shown.'),
    'annual_cost_of_capital': _parameter(0.12, 'Illustrative annual rate for scenarios; not an observed financing rate.'),
    'chargeback_assumed_response_business_days': _parameter(
        5, 'Risk countdown only if the acquirer deadline is missing; not a provider SLA.', _RECOVERY),
    'partner_reminder_business_days': _parameter(
        5, 'Remind a partner that has not answered a handoff, and name who takes it further; not a provider SLA.',
        _RECOVERY),
})


def get_parameter(name: str) -> int | float | bool | str:
    return PARAMETERS[name]['value']
