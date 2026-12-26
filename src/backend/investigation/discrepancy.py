"""Recompute a signed gap from immutable evidence, independently of delivery order."""
from collections import defaultdict
from collections.abc import Iterable

from backend.common.discrepancy import AUTHORITY, CAUSES, SOURCES, Event, money_key


def settle(gap_vnd: int, events: Iterable[Event]) -> dict:
    if type(gap_vnd) is not int:
        raise ValueError('gap_vnd phải là số nguyên.')
    groups = defaultdict(set)
    for event in events:
        groups[event.event_id].add(event)
    unique = {key: next(iter(group)) for key, group in sorted(groups.items()) if len(group) == 1}
    conflicts = {'IDENTITY'} if len(unique) != len(groups) else set()
    withdrawn, disputed, waiting = set(), set(), set()
    claims = []
    for key, event in unique.items():
        if event.kind == 'credit':
            claims.append(event)
        elif event.kind == 'assert':
            if event.source in AUTHORITY[event.cause] and (event.source != 'ENGINE' or event.evidence_ids):
                claims.append(event)
            else:
                disputed.add(key)
        elif event.kind == 'dispute' and event.doc_id:
            disputed.add(key)
        elif event.refers not in groups:
            waiting.add(event.refers)
        elif target := unique.get(event.refers):
            if target.kind == 'credit' and event.kind == 'withdraw' and event.source == 'BANK':
                withdrawn.add(target.event_id)
            elif target.kind != 'assert':
                conflicts.add('INVALID_REFERENCE')
            elif (event.kind == 'withdraw' and event.source in AUTHORITY[target.cause]
                  and (event.source != 'ENGINE' or target.source == 'ENGINE' and event.evidence_ids)):
                withdrawn.add(target.event_id)
            else:
                disputed.add(key)

    live = [e for e in claims if e.event_id not in withdrawn]
    details = []
    lines = _breakdown(live, conflicts, details)
    active = [key for line in lines for key in line['event_ids']]
    deductions = [line for line in lines if line['cause']]
    payments = [line for line in lines if not line['cause']]
    due = gap_vnd - sum(line['amount_vnd'] for line in deductions)
    if gap_vnd * due < 0 or (not gap_vnd and due):
        conflicts.add('OVER_EXPLAINED')
    paid = sum(line['amount_vnd'] for line in payments)
    left = due - paid
    surplus = max(0, -left) if paid and due >= 0 else 0
    status = 'OPEN' if left or disputed or waiting else 'EXPLAINED'
    if conflicts or surplus:
        status = 'CONFLICT' if conflicts else 'SURPLUS'
    explained = gap_vnd - left
    return dict(status=status, gap_vnd=gap_vnd, explained_vnd=explained, unexplained_vnd=left,
                gross_vnd=sum(abs(line['amount_vnd']) for line in lines), by_cause=deductions,
                payments=payments, paid_later_vnd=paid, surplus_vnd=surplus,
                conflict_details=details,
                active=sorted(set(active)), withdrawn=sorted(withdrawn), disputed=sorted(disputed),
                waiting_for=sorted(waiting), conflicts=sorted(conflicts), evidence_ids=sorted(groups))


def _clash(reason, events, difference):
    return dict(reason=reason, difference_vnd=difference,
                records=[dict(line_id=e.covers, document_id=e.doc_id, source=e.source,
                              amount_vnd=e.amount_vnd, order_id=e.order_id, cause=e.cause,
                              evidence_ids=list(e.evidence_ids)) for e in events])


def _breakdown(claims, conflicts, clashes):
    """Match document lines first. Engine amounts are totals for the order and cause."""
    groups, engine, documented = defaultdict(list), defaultdict(list), defaultdict(list)
    for e in claims:
        if e.source == 'ENGINE':
            engine[e.order_id, e.cause].append(e)
        elif e.covers:
            groups[money_key(e.cause, e.order_id, e.covers, e.reference, e.line_type, e.at)].append(e)
        else:
            groups[e.cause, (e.order_id, e.amount_vnd)].append(e)

    blocked = set()
    for group in groups.values():
        first = group[0]
        if len(group) > 1 and (not all(e.doc_id and e.covers for e in group)
                               or len({(e.order_id, e.amount_vnd) for e in group}) != 1):
            conflicts.add('SAME_MONEY_TWICE')
            amounts = [e.amount_vnd for e in group]
            clashes.append(_clash('SAME_MONEY_TWICE', group, max(amounts) - min(amounts)))
            blocked.update((e.order_id, e.cause) for e in group)
            continue
        documented[first.order_id, first.cause].append(group)

    lines = []
    for key in sorted(engine.keys() | documented.keys()):
        totals, details = engine[key], documented[key]
        if totals and key in blocked:
            continue
        if totals and details:
            # Match both signs. Offsetting details cannot hide an extra debit and credit.
            for sign in (-1, 1):
                expected = [e for e in totals if e.amount_vnd * sign > 0]
                parts = [g for g in details if g[0].amount_vnd * sign > 0]
                difference = sum(e.amount_vnd for e in expected) - sum(g[0].amount_vnd for g in parts)
                if difference:
                    conflicts.add('ENGINE_MISMATCH')
                    clashes.append(_clash('ENGINE_MISMATCH', totals + [e for g in details for e in g],
                                          abs(difference)))
                    break
            else:
                for group in details:
                    refs = [e for e in totals if e.amount_vnd * group[0].amount_vnd > 0]
                    lines.append(_line(group, refs))
            continue
        lines.extend(_line(group) for group in details)
        lines.extend(_line([event]) for event in totals)
    return lines


def _line(group, corroboration=()):
    first = group[0]
    sources = [*group, *corroboration]
    return dict(cause=first.cause, title=CAUSES[first.cause] if first.cause else 'Tiền trả bù', event_id=first.event_id,
                amount_vnd=first.amount_vnd, covers=first.covers, source=first.source,
                line_type=first.line_type, line_ids=sorted({e.covers for e in group if e.covers}),
                order_id=first.order_id, event_ids=[e.event_id for e in sources],
                evidence_ids=sorted({ref for e in sources for ref in e.evidence_ids}),
                document_ids=sorted({e.doc_id for e in sources if e.doc_id}))
