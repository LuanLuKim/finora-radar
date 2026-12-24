"""Read-only tools exposing only case-bound, masked projections."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import json

from backend.agents.pii import REDACTED, mask_pii, pii_values
from backend.agents.runner import ReadTool
from backend.common.canonical import to_plain
from backend.contracts.models import SimilarCase
from backend.data_integration.models import NormalizedDataSnapshot
from backend.policy_engine.projections import InvestigationView, on_file

from .case_file import TICKET_FIELDS, case_file
from .scope import RECORD_FIELDS, CaseScope
from .recheck import payments_of, recheck
from .simulation import MAX_PAIRS, SIMULATION_REF
from .ways import combined_trials

# The whole tool budget of one investigation, first reads and simulations included. The model is told what remains.
MAX_TOOL_CALLS = 8


def object_schema(properties: dict, *required: str) -> dict:
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 180}


def bounded_list(items: dict, limit: int = 16) -> dict:
    return {'type': 'array', 'items': items, 'maxItems': limit}


@dataclass(frozen=True)
class KnowledgeReads:
    search: Callable[[dict], list]
    similar: Callable[[], list]
    alerts: Callable[[], list]
    lessons: Callable[[], tuple[list, int]] = lambda: ([], 0)
    ways: Callable[[], list] = lambda: []


@dataclass
class InvestigationTools:
    scope: CaseScope
    policy: InvestigationView
    knowledge: KnowledgeReads
    playbook: Callable[[str], dict | None]
    sensitive: set[str]
    allowed_records: dict[str, dict] = field(default_factory=dict, init=False)
    knowledge_refs: dict[str, str] = field(default_factory=dict, init=False)
    similar_cases: dict[str, SimilarCase] = field(default_factory=dict, init=False)
    simulations: dict[str, dict] = field(default_factory=dict, init=False)
    calls: list[dict] = field(default_factory=list, init=False)
    _done: dict[str, dict] = field(default_factory=dict, init=False)
    _memory: tuple | None = field(default=None, init=False)

    def _mask(self, data: dict, *, authored: str = 'omit') -> dict:
        return mask_pii(to_plain(data), known_values=self.sensitive, authored=authored)

    def _expose(self, data: dict[str, dict], *, claimable: bool = True, authored: str = 'omit') -> dict:
        safe = self._mask(data, authored=authored)
        if claimable:
            for ref, projection in safe.items():
                self.allowed_records.setdefault(ref, {}).update(projection)
        return safe

    def _case(self, case_key: str) -> None:
        if case_key != self.scope.case.case_key:
            raise PermissionError('case outside investigation scope')

    def read_trace(self, case_key: str) -> dict:
        self._case(case_key)
        rows = {f'trace:{index}': {
            **step.to_dict(), 'source_refs': [ref for ref in step.source_refs if ref in self.scope.records],
        } for index, step in enumerate(self.scope.trace[:30], 1)}
        for index, fact in enumerate(self.scope.review_facts()[:10], 1):
            rows[f'trace:review:{index}'] = {**fact, 'source_refs': fact['source_refs'][:30]}
        return self._expose(rows)

    def read_records(self, ref_list: list[str], fields: list[str]) -> dict:
        if any(ref not in self.scope.records for ref in ref_list):
            raise PermissionError('record outside investigation scope')
        return self._expose({ref: {field: self.scope.records[ref].fields[field] for field in sorted(set(fields))
                                   if field in RECORD_FIELDS.get(self.scope.records[ref].collection, TICKET_FIELDS).split()
                                   and field in self.scope.records[ref].fields} for ref in ref_list})

    def read_case_file(self, case_key: str) -> dict:
        """Every record of the case with its original wording. Labels stand for people."""
        self._case(case_key)
        return self._expose(case_file(self.scope, self.scope.people))

    def shop_memory(self) -> tuple[list[dict], int]:
        """Every confirmed lesson for this kind of case that fits the briefing, and how many are left out."""
        if self._memory is not None:
            return self._memory
        lines, more = self.knowledge.lessons()
        kept = []
        for index, row in enumerate(lines):
            safe = self._mask({str(index): {'statement': row['statement']}}, authored='guard')[str(index)]
            if safe['statement'] != REDACTED:
                kept.append({**row, 'statement': safe['statement'], 'ids': list(row['ids'])})
                self.knowledge_refs.update((key, f'{key}@{version}') for key, version in row['ids'].items())
        self._memory = kept, more
        return self._memory

    def search_link_candidates(self, case_key: str) -> dict:
        self._case(case_key)
        rows = [{'source': str(link.source), 'target': str(link.target), 'relation': link.relation,
                 'status': link.status, 'rule_id': link.rule_id} for link in self.scope.links]
        rows.extend({'source': task.target, 'target': candidate, 'relation': task.kind,
                     'status': 'candidate', 'task_key': task.task_key}
                    for task in self.scope.tasks if task.target in self.scope.records
                    for candidate in task.candidates if candidate in self.scope.records)
        ranked = sorted(rows, key=lambda row: (row['status'] == 'confirmed', row['source'], row['target'],
                                                row['relation'], row.get('rule_id', '')))
        return self._expose({f'link:{index}': row for index, row in enumerate(ranked[:30], 1)})

    def read_contract(self, contract_id: str) -> dict:
        eligible = {order.expected.contract_id for order in self.scope.orders}
        if contract_id not in eligible:
            raise PermissionError('contract outside investigation scope')
        return self._expose({f'contract:{term.contract_id}': to_plain(term) for term in self.policy.contracts
                             if term.merchant_id == self.scope.case.merchant_id and term.contract_id == contract_id})

    def read_playbook(self, code: str) -> dict:
        if code not in self.scope.codes:
            raise PermissionError('cause code outside investigation scope')
        cause = self.policy.root_causes.get(code)
        return self._expose({f'policy:{code}': {'taxonomy': to_plain(cause), 'playbook': self._for_this_case(code)}},
                            claimable=False)

    def _for_this_case(self, code: str) -> dict | None:
        """The playbook's checklist, split into what the dossier already holds and what is still to be obtained."""
        playbook = self.playbook(code)
        if not playbook:
            return playbook
        cited = {ref for finding in self.scope.findings for ref in finding.evidence}
        cited.update(ref for step in self.scope.trace for ref in step.source_refs)
        held = on_file(self.scope.records, {order.order_id for order in self.scope.orders}, cited,
                       playbook['evidence_checklist'])
        if not held:
            return playbook
        return {**playbook, 'evidence_on_file': held,
                'evidence_checklist': [name for name in playbook['evidence_checklist'] if name not in held]}

    def search_knowledge(self, subject: dict) -> dict:
        result = {}
        for item in self.knowledge.search(subject)[:5]:
            item = to_plain(item)
            if item.get('merchant_id') != self.scope.case.merchant_id:
                continue
            item_id = item['item_id']
            result[item_id] = {name: item.get(name) for name in ('tier', 'subject', 'statement', 'evidence_basis', 'version', 'confirmed_uses')
                               if name in item}
        # Knowledge statements are Finora-authored and confirmed by a named person: keep them unless they look personal.
        safe = self._expose(result, claimable=False, authored='guard')
        for item_id, item in safe.items():
            version = item['version']
            self.knowledge_refs[item_id] = f'{item_id}@{version}' if type(version) is int else item_id
        return safe

    def find_similar_cases(self, case_key: str) -> dict:
        self._case(case_key)
        result = {}
        for item in self.knowledge.similar()[:5]:
            item = to_plain(item)
            if item.get('merchant_id', self.scope.case.merchant_id) != self.scope.case.merchant_id:
                continue
            result[item['case_key']] = {key: item[key] for key in ('score', 'matched_features', 'outcome')}
        safe = self._expose(result, claimable=False)
        self.similar_cases.update({key: SimilarCase(case_key=key, **item) for key, item in safe.items()})
        return safe

    def list_alerts(self) -> dict:
        alerts = [to_plain(item) for item in self.knowledge.alerts()]
        return self._expose({item['alert_id']: {key: item[key] for key in ('type', 'subject', 'metric', 'threshold')}
                             for item in alerts[:10] if item.get('merchant_id') == self.scope.case.merchant_id},
                            claimable=False)

    def simulate_allocation(self, hypothesis: list[dict] | None = None) -> dict:
        if any(ref not in self.scope.records for pair in hypothesis or () for ref in pair.values()):
            # Same answer for an unknown record and for one this case may not see, so nothing leaks.
            return {'not_simulated': {'basis': 'simulation_only', 'outcome': 'record_not_available',
                                      'message': 'Use only refs from open_allocations or records already read.'}}
        start = len(self.simulations) + 1
        rows = {f'{SIMULATION_REF}{index}': row
                for index, row in enumerate([*self.scope.trial.run(hypothesis or ()),
                                             *(() if hypothesis else combined_trials(self.scope))], start)}
        if hypothesis and (plan := payments_of(self.scope, hypothesis)):
            next(iter(rows.values()))['reconciliation'] = recheck(self.scope, plan)
        safe = self._expose(rows, claimable=False)
        self.simulations.update(safe)
        return safe or {'nothing_to_simulate': {'basis': 'simulation_only', 'outcome': 'no_open_allocation'}}

    def definitions(self) -> list[ReadTool]:
        case = object_schema({'case_key': TEXT}, 'case_key')
        subject = object_schema({key: TEXT for key in ('channel', 'partner', 'code', 'fee_type', 'account', 'step')})
        records = object_schema({'ref_list': bounded_list(TEXT), 'fields': bounded_list(TEXT)}, 'ref_list', 'fields')
        return [
            self._tool(self.read_trace, 'Read engine trace, source refs and review facts. A refund balance '
                       'remaining_vnd can exceed max_new_request_vnd while another request is pending.', case),
            self._tool(self.read_records, 'Read approved fields from case-linked records.', records),
            self._tool(self.search_link_candidates, 'Compare case-scoped confirmed, candidate and conflicting links.', case),
            self._tool(self.read_contract, 'Read one contract referenced by this case.',
                       object_schema({'contract_id': TEXT}, 'contract_id')),
            self._tool(self.read_playbook, 'Read the cause taxonomy and playbook for a case code.',
                       object_schema({'code': TEXT}, 'code')),
            self._tool(self.search_knowledge, 'Read merchant-local historical context, not evidence.',
                       object_schema({'subject': subject}, 'subject')),
            self._tool(self.find_similar_cases, 'Read similar merchant cases, not evidence.', case),
            self._tool(self.list_alerts, 'Read merchant-local alerts, not evidence.', object_schema({})),
            self._tool(self.simulate_allocation, 'Try an allocation on a copy under the exact matching rule. Writes nothing '
                       'and is not evidence. Give hypothesis pairs (source bank_statement: or settlement_lines:, target '
                       'payments:, settlements: or sales_orders:) to test one hypothesis, or omit it to list every '
                       'allocation still possible in this case, then every merged or split payment and every partner payout whose sums agree. '
                       'A stated hypothesis is also run through the whole reconciliation: see `reconciliation`.',
                       object_schema({'hypothesis': bounded_list(
                           object_schema({'source': TEXT, 'target': TEXT}, 'source', 'target'), MAX_PAIRS)})),
        ]

    def prefetch(self) -> list[ReadTool]:
        case = object_schema({'case_key': TEXT}, 'case_key')
        return [self._tool(self.read_trace, '', case), self._tool(self.read_case_file, '', case)]

    @property
    def remaining_calls(self) -> int:
        return MAX_TOOL_CALLS - sum(call['status'] == 'ok' for call in self.calls)

    def _tool(self, method: Callable[..., dict], description: str, schema: dict) -> ReadTool:
        def read(merchant_id: str, args: dict) -> dict:
            entry = {'tool': method.__name__, 'refs': [], 'status': 'denied'}
            self.calls.append(entry)
            if merchant_id != self.scope.case.merchant_id:
                raise PermissionError('merchant outside investigation scope')
            key = json.dumps([self.scope.case.release_id, method.__name__, _normal(args)], sort_keys=True,
                             ensure_ascii=False)
            if earlier := self._done.get(key):
                # Same question on the same release: point back to the answer and keep the budget.
                entry.update(refs=earlier['refs'], status='repeated')
                return {'already_answered': {
                    'tool': method.__name__, 'result_refs': earlier['refs'], 'remaining_tool_calls': self.remaining_calls,
                    'message': 'Identical call on the same data. It was not run again. Use the earlier result, '
                               'change the arguments, or conclude.'}}
            if not self.remaining_calls:
                entry['status'] = 'tool_limit'
                raise ValueError('investigation tool budget exhausted')
            result = method(**args)
            entry.update(refs=list(result), status='ok')
            self._done[key] = entry
            return result

        return ReadTool(method.__name__, description, schema, read)


def _normal(value):
    """Arguments that ask the same question compare equal: list order, duplicates and empty options do not matter."""
    if isinstance(value, dict):
        return {key: _normal(item) for key, item in value.items() if item not in (None, [], {})}
    if isinstance(value, list):
        return sorted({json.dumps(_normal(item), sort_keys=True, ensure_ascii=False) for item in value})
    return value


def snapshot_pii(scope: CaseScope, snapshot: NormalizedDataSnapshot) -> set[str]:
    """Collect known private values without passing raw records to the runner."""
    return set().union(*(pii_values(record.fields) for collection in RECORD_FIELDS
                         for record in snapshot.records(collection)
                         if record.merchant_id == scope.case.merchant_id))
