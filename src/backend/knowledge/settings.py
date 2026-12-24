"""Read C14 thresholds and provenance from C12."""
from pathlib import Path
from os import environ

from backend.policy_catalog import PolicySnapshot
from backend.policy_catalog.parameters import PARAMETERS, Parameter


def parameter(name: str, policy: PolicySnapshot | None = None) -> Parameter:
    configured = policy.params.get(name) if policy else None
    if isinstance(configured, dict):
        return {**PARAMETERS[name], **configured}
    if configured is not None:
        return {**PARAMETERS[name], "value": configured, "source": policy.policy_id}
    return dict(PARAMETERS[name])


def dataset_root(dataset: str | Path | None) -> Path:
    from backend.common.paths import DEFAULT_DATASET

    return Path(dataset or environ.get("FINORA_DATASET") or DEFAULT_DATASET)
