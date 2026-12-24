"""Record masked decisions in the append-only audit trail."""
from backend.agents.pii import mask_pii
from backend.shared_state.errors import VersionConflict
from backend.shared_state.zones import ZoneStore

from .authz import require
from .identity import Principal


class AuditedRefusal(VersionConflict):
    """A refused signature or handoff that is itself recorded after the rollback."""
    action = ''

    def __init__(self, message: str, detail: dict) -> None:
        super().__init__(message)
        self.detail = detail


def record_audit(store: ZoneStore, merchant_id: str, principal: Principal, action: str,
                 subject_ref: str, detail: dict) -> dict:
    require(principal, merchant_id, 'read')
    return store.audit(merchant_id, principal.account_id, action, subject_ref, mask_pii(detail))


def audit_trail(store: ZoneStore, merchant_id: str, principal: Principal,
                subject_ref: str | None = None) -> list[dict]:
    require(principal, merchant_id, 'read')
    return store.audit_trail(merchant_id, subject_ref)
