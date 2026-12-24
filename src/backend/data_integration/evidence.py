"""S06 evidence intake with reduced coupling (feedback 3.4).

C01 does not know case/action/obligation internals. C06/C11 issue an opaque
``EvidenceBinding`` (who may attach what to which exact target, for which
purpose). C01 only verifies the binding through an injected verifier, checks
tenant scope and file safety, pins the artifact and authors the event intent.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from backend.common.canonical import digest

from .intake import capture_artifact
from .models import EventIntent, IntakeIssue, Retryability, Severity, SourceArtifact

ALLOWED_EXTENSIONS = (".csv", ".pdf", ".png", ".jpg", ".jpeg")   # [DESIGN] C11 owns the final allowlist
MAX_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class EvidenceBinding:
    binding_id: str
    merchant_id: str
    target_ref: str          # exact case/action/obligation sub-ref, opaque to C01
    purpose: str             # "outcome" | "verification_answer"
    expires_at: datetime | None = None


class BindingVerifier(Protocol):
    def verify(self, token: str, at: datetime) -> EvidenceBinding | None: ...


@dataclass(frozen=True)
class EvidenceRef:
    evidence_id: str
    merchant_id: str
    artifact: SourceArtifact
    kind: str                # document | structured_source
    binding_id: str
    target_ref: str
    purpose: str
    received_at: datetime


@dataclass(frozen=True)
class EvidenceCandidate:
    evidence: EvidenceRef
    intents: tuple[EventIntent, ...]


def prepare_evidence(merchant_scope: str, filename: str, data: bytes, binding_token: str,
                     verifier: BindingVerifier, receipt_id: str, received_at: datetime
                     ) -> EvidenceCandidate | IntakeIssue:
    if received_at.utcoffset() is None:
        raise ValueError("received_at must be offset-aware")
    binding = verifier.verify(binding_token, received_at)
    if (binding is None or not binding.binding_id or not binding.target_ref
            or binding.purpose not in ("outcome", "verification_answer")
            or (binding.expires_at is not None and (binding.expires_at.utcoffset() is None
                                                    or received_at >= binding.expires_at))):
        return IntakeIssue("BINDING_INVALID", Severity.BLOCKING, Retryability.USER_ACTION, None, merchant_scope, None,
                           "evidence binding is unknown, revoked or expired",
                           "Request a fresh upload link from the case.")
    if binding.merchant_id != merchant_scope:
        return IntakeIssue("BINDING_SCOPE_MISMATCH", Severity.BLOCKING, Retryability.NONE, None, merchant_scope, None,
                           "binding belongs to another merchant scope", "No retry; report to governance.")
    if any(char in filename for char in "/\\:\0") or not filename.lower().endswith(ALLOWED_EXTENSIONS):
        return IntakeIssue("EVIDENCE_TYPE_NOT_ALLOWED", Severity.BLOCKING, Retryability.USER_ACTION, None,
                           merchant_scope, None, "file type not in the allowlist",
                           "Upload CSV, PDF or an image.")
    if len(data) > MAX_BYTES or not data:
        return IntakeIssue("EVIDENCE_SIZE_INVALID", Severity.BLOCKING, Retryability.USER_ACTION, None,
                           merchant_scope, None, "file empty or over the size limit", "Upload a smaller file.")
    art = capture_artifact(f"evidence/{filename}", data, receipt_id, received_at)
    kind = "structured_source" if filename.lower().endswith(".csv") else "document"
    # evidence identity = content + binding; the same file on two bindings is two evidence refs
    eid = "EVD-" + digest({"sha": art.sha256, "merchant": merchant_scope, "binding": binding.binding_id})[:16]
    ev = EvidenceRef(eid, merchant_scope, art, kind, binding.binding_id, binding.target_ref, binding.purpose,
                     received_at)
    intents: tuple[EventIntent, ...] = ()
    if binding.purpose == "outcome":
        intents = (EventIntent("OutcomeEvidenceReceived", merchant_scope, (eid, binding.target_ref),
                               {"binding_id": binding.binding_id, "kind": kind}),)
    return EvidenceCandidate(ev, intents)
