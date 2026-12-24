"""Construct immutable, explicitly simulated recovery handoffs."""
from dataclasses import dataclass

from backend.common.canonical import digest
from backend.contracts import JsonContract, ResolutionProposal

SIMULATION_LABEL = 'MÔ PHỎNG — Finora không gửi thật'


@dataclass(frozen=True)
class HandoffRecord(JsonContract):
    handoff_id: str
    merchant_id: str
    case_key: str
    proposal_id: str
    proposal_version: int
    scope_key: str
    actor: str
    at: str
    mode: str
    label: str
    simulated: bool
    package: dict


def handoff_id(merchant_id: str, proposal: ResolutionProposal) -> str:
    return 'HOF-' + digest([merchant_id, proposal.proposal_id, proposal.version])[:24]
