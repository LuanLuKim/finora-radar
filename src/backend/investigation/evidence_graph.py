"""H5. The records behind each conclusion, kept as a graph that can be walked in both directions.

A conclusion stores every lookup it made, including lookups that returned nothing. A record that arrives later matches one
of those lookups, so the conclusion is found again without scanning every order. Lookups always carry the merchant.
"""
from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field

# kind -> fields a record can be looked up by
KEYS = {'sales_orders': ('order_id',), 'payments': ('order_id',), 'refunds': ('order_id',), 'obligations': ('order_id',),
        'settlement_lines': ('provider_txn_id', 'settlement_id'), 'settlements': ('settlement_id',),
        'bank_statement': ('end_to_end_id',), 'contracts': ('method_code',), 'source_gaps': ('source',),
        # one complaint about two debit notices, see mei.py
        'mei_ledger': ('account',), 'mei_bank': ('account',), 'mei_reversals': ('txn_id',), 'mei_allocation': ('txn_id',),
        'mei_invoices': ('txn_id',), 'mei_state': ('source',)}
MAX_NODES = 200


@dataclass(frozen=True)
class Row:
    merchant_id: str
    kind: str
    key: str
    fields: dict
    source_id: str                  # two copies of one original share this
    available_at: str | None = None
    permitted: bool = True
    replaced_by: str | None = None

    @property
    def id(self) -> str:
        return f'{self.kind}:{self.key}'

    def lookups(self) -> list[tuple]:
        return [(self.merchant_id, self.kind, name, self.fields[name]) for name in KEYS[self.kind]
                if self.fields.get(name) not in (None, '')]


@dataclass
class Index:
    as_of: str
    rows: dict[tuple, Row]
    by_lookup: dict[tuple, list[Row]]
    reads: int = 0

    def orders(self) -> list[tuple[str, str]]:
        return sorted({(r.merchant_id, r.fields['order_id']) for r in self.rows.values() if r.kind == 'sales_orders'})

    def find(self, lookup: tuple) -> list[Row]:
        """Records of one lookup. Identical copies of one source count once, differing copies are all returned."""
        found = self.by_lookup.get(lookup, ())
        self.reads += len(found)
        out = []
        for row in found:
            if not any(row.source_id == seen.source_id and row.fields == seen.fields for seen in out):
                out.append(row)
        return out


def build(rows: Iterable[Row], as_of: str) -> Index:
    """Index what was known and readable at ``as_of``. Both times are ISO instants with the same offset."""
    known = {(r.merchant_id, r.kind, r.key): r for r in rows
             if r.permitted and (r.available_at is None or r.available_at <= as_of)}
    current = {k: r for k, r in known.items() if r.replaced_by is None or (r.merchant_id, r.kind, r.replaced_by) not in known}
    by_lookup = defaultdict(list)
    for row in sorted(current.values(), key=lambda r: (r.merchant_id, r.kind, r.key)):
        for lookup in row.lookups():
            by_lookup[lookup].append(row)
    return Index(as_of, current, dict(by_lookup))


@dataclass
class Graph:
    """Conclusions are (merchant, order, claim)."""
    lookups: dict[tuple, dict[tuple, list[Row]]] = field(default_factory=dict)
    children: dict[tuple, list[tuple]] = field(default_factory=dict)
    readers: dict[tuple, set[tuple]] = field(default_factory=lambda: defaultdict(set))

    def start(self, conclusion: tuple, children: Iterable[tuple] = ()) -> None:
        for lookup in self.lookups.get(conclusion, ()):
            self.readers[lookup].discard(conclusion)
        self.lookups[conclusion], self.children[conclusion] = {}, list(children)

    def note(self, conclusion: tuple, lookup: tuple, rows: list[Row]) -> None:
        self.lookups[conclusion][lookup] = rows
        self.readers[lookup].add(conclusion)

    def drop(self, conclusion: tuple) -> None:
        self.start(conclusion)
        del self.lookups[conclusion], self.children[conclusion]

    def why(self, conclusion: tuple, limit: int = MAX_NODES) -> dict:
        """Walk from a conclusion to its records. A walk cut by ``limit`` says that it is incomplete."""
        if conclusion not in self.lookups:
            raise KeyError('unknown conclusion')
        nodes, edges, queue, complete = {}, [], deque([conclusion]), True

        def add(key, **node):
            if key not in nodes and len(nodes) >= limit:
                return False
            nodes.setdefault(key, node)
            return True

        name = lambda c: f'claim:{c[1]}:{c[2]}'
        add(name(conclusion), id=name(conclusion), kind='claim')
        done = set()
        while queue:
            at = queue.popleft()
            if at in done:
                continue
            done.add(at)
            for child in self.children[at]:
                if add(name(child), id=name(child), kind='claim'):
                    edges.append(dict(source=name(at), target=name(child), relation='requires'))
                    queue.append(child)
                else:
                    complete = False
            for (_, kind, by, value), rows in self.lookups[at].items():
                if not rows and add(f'empty:{kind}:{value}', id=f'empty:{kind}:{value}', kind='empty_lookup'):
                    edges.append(dict(source=name(at), target=f'empty:{kind}:{value}', relation=f'looked_up_by_{by}'))
                for row in rows:
                    if add(row.id, id=row.id, kind=kind, source_id=row.source_id, available_at=row.available_at):
                        edges.append(dict(source=name(at), target=row.id, relation=f'found_by_{by}'))
                    else:
                        complete = False
        return dict(nodes=list(nodes.values()), edges=edges, complete=complete)

    def reached(self, before: Index, after: Index) -> dict:
        """Conclusions a difference between two observations can move, and records that carry no link at all."""
        touched = [row for key in before.rows.keys() | after.rows.keys()
                   if (old := before.rows.get(key)) != (new := after.rows.get(key)) for row in (old, new) if row]
        found = {c for row in touched for lookup in row.lookups() for c in self.readers.get(lookup, ())}
        return dict(orders={c[:2] for c in found} | {(r.merchant_id, r.fields['order_id']) for r in touched if r.kind == 'sales_orders'},
                    unplaced=sorted({row.id for row in touched if not row.lookups()}))
