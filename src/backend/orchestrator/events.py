"""L1 section 10 contracts and their actual MVP delivery mechanisms."""
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class EventRoute:
    producer: str
    consumers: tuple[str, ...]
    delivery: str
    handler: str | None = None


EVENTS: Mapping[str, EventRoute] = MappingProxyType({
    'DataSnapshotReady': EventRoute('C01', ('C02',), 'pipeline'),
    'ReconcileRequested': EventRoute('C13', ('C02',), 'command'),
    'FindingsPublished': EventRoute('C02', ('C06', 'C07', 'C13', 'C14'), 'release', 'publish'),
    'VerificationRequired': EventRoute('C02', ('C03', 'C04'), 'release', 'publish'),
    'EvidenceProposed': EventRoute('C03', ('C02',), 'not_implemented'),
    'HumanDecisionRecorded': EventRoute('C04', ('C02',), 'not_implemented'),
    'FindingChanged': EventRoute('C02', ('C06', 'C07'), 'release', 'publish'),
    'VerifiedDraftCandidate': EventRoute('C05', ('C11',), 'inline'),
    'ResolutionPlanProposed': EventRoute('C05', ('C06', 'C11'), 'outbox', '_bind_plan'),
    'ApprovalRecorded': EventRoute('C11', ('C06',), 'outbox', '_apply_approval'),
    'RequestHandoff': EventRoute('C13', ('C06',), 'command'),
    'ReportProgress': EventRoute('C13', ('C06',), 'command'),
    'HandoffRecorded': EventRoute('C06', ('C06', 'C13'), 'projection'),
    'OutcomeEvidenceReceived': EventRoute('C01', ('C02', 'C06'), 'demo'),
    'OutcomeVerified': EventRoute('C02', ('C06', 'C07'), 'release', 'publish'),
    'GoalsOrConstraintsChanged': EventRoute('C10', ('C07',), 'outbox', '_apply_context'),
    'StrategySelected': EventRoute('C10', ('C07', 'C13'), 'outbox', '_project_selection'),
    'KnowledgeUpdated': EventRoute('C14', ('C03', 'C05', 'C07', 'C13'), 'projection'),
    'ConfirmKnowledge': EventRoute('C13', ('C11', 'C14'), 'command'),
    'RejectKnowledge': EventRoute('C13', ('C11', 'C14'), 'command'),
    'AddBusinessNote': EventRoute('C13', ('C11', 'C14'), 'command'),
    'EscalateAlert': EventRoute('C13', ('C11', 'C14'), 'command'),
    'NewMonitoringData': EventRoute('C01', ('C07',), 'projection', 'monitor_release'),
    'InvestigationCompleted': EventRoute('C03', ('C14',), 'outbox', '_harvest_investigation'),
    'HumanDispositionRecorded': EventRoute('C04', ('C14',), 'outbox', '_harvest_disposition'),
    'CaseOutcomeRecorded': EventRoute('C06', ('C14',), 'outbox', '_harvest_outcome'),
    'CaseReopened': EventRoute('C06', ('C13',), 'projection'),
    'ConsentGranted': EventRoute('C11', ('C10',), 'outbox', '_project_consent'),
    'ConsentRevoked': EventRoute('C11', ('C10',), 'outbox', '_project_consent'),
})
