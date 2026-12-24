"""F2 projects the catalogue per case. Only these typed facts cross the agent boundary."""
from __future__ import annotations

from dataclasses import dataclass

from backend.common.canonical import to_plain
from backend.policy_catalog.actions import ActionSpec, actions_for, get_action
from backend.policy_catalog.evidence import on_file  # noqa: F401
# Recovery reads these through the engine, never from the catalogue.
from backend.policy_catalog.case_priority import deadline_at_risk, policy_day, priority_rank, response_deadline  # noqa: F401
from backend.policy_catalog.parameters import get_parameter
from backend.policy_catalog.playbooks import get_playbook


@dataclass(frozen=True)
class InvestigationView:
    contracts: tuple
    root_causes: dict


def investigation_view(ctx, scope):
    if ctx.merchant_id != scope.case.merchant_id or ctx.policy.merchant_id != ctx.merchant_id:
        raise PermissionError('policy scope mismatch')
    linked = {order.expected.contract_id for order in scope.orders}
    return InvestigationView(tuple(t for t in ctx.policy.contracts
                                   if t.contract_id in linked and t.merchant_id == ctx.merchant_id),
                             dict(ctx.policy.root_causes))


def investigation_playbook(code):
    return to_plain(get_playbook(code))


def procedure_rules(codes):
    by_code = {code: [to_plain(a) for a in actions_for(code)] for code in dict.fromkeys(codes)}
    defaults = {k: to_plain(get_action(k)) for k in ('wait_and_recheck', 'no_action', 'request_evidence')}
    return dict(actions=by_code, defaults=defaults, similar_case_k=int(get_parameter('similar_case_k')),
                notice_review_days=int(get_parameter('chargeback_assumed_response_business_days')))


def allowed_actions(procedures):
    """Rebuild the immutable projection without looking up the catalogue a second time."""
    def action(row):
        return ActionSpec(**{**row, **{key: frozenset(row[key]) for key in ('cause_codes', 'rails', 'channels')}})

    return (lambda name: action(procedures['defaults'][name]),
            lambda code: tuple(action(r) for r in procedures['actions'].get(code, ())))
