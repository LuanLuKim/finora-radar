"""Read-only credit history for one principal. Only final credits reduce the amount still due."""
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Entry:
    scope: str
    eid: str
    at: str
    kind: str
    amount: int
    ref: str = ''
    seq: int | None = None


def _net(scope, principal, parts):
    # Adapted from ReconPilot e05496e73aa88a16777b62236f86af45158d6e45,
    # backend/app/reconciliation.py L367-375. MIT, see ReconPilot.LICENSE.
    # No fee or tax on this principal. Only final credits offset the reference.
    processed = sum(value for owner, status, value in parts
                    if owner == scope and status == 'processed')
    return principal - processed


def trace(scope: str, principal: int, events: Iterable[Entry]) -> dict:
    seen, history = {}, []

    def hold(reason, waiting=None):
        return dict(state='WAITING' if waiting else 'REVIEW', reason=reason, remaining=None,
                    temporary=None, net_credit=None, waiting_for=waiting or [], history=history,
                    evidence=sorted(seen), action='verify_source')

    if not scope or type(principal) is not int or principal <= 0:
        return hold('invalid_reference')
    entries = {e for e in events if e.scope == scope}
    if not entries:
        return hold('missing_events')
    for e in entries:
        if not e.eid or not e.at or type(e.amount) is not int or e.amount <= 0:
            return hold('invalid_event')
        seen[e.eid] = e
    if len(seen) != len(entries):
        return hold('conflicting_identity')
    missing = sorted({e.ref for e in entries if e.ref and e.ref not in seen})
    if missing:
        return hold('missing_reference', missing)
    numbered = all(e.seq is not None for e in entries)
    if numbered:
        if any(type(e.seq) is not int or e.seq <= 0 for e in entries):
            return hold('invalid_event')
        if len({e.seq for e in entries}) != len(entries):
            return hold('conflicting_identity')
    ordered = sorted(entries, key=lambda e: e.seq if numbered else (e.at, e.eid))

    # Each reversal reserves exactly what it removed. Restoring spends that reserve once.
    balances, reversed_parts = {}, {}
    for e in ordered:
        if numbered and e.seq != len(history) + 1:
            return hold('missing_predecessor')
        if e.kind in ('temporary', 'posted') and not e.ref:
            balances[e.eid] = [e.amount, 0] if e.kind == 'temporary' else [0, e.amount]
        elif e.kind == 'confirm' and e.ref in balances:
            pair = balances[e.ref]
            if e.amount > pair[0]:
                return hold('excess_confirmation')
            pair[0] -= e.amount
            pair[1] += e.amount
        elif e.kind == 'reverse' and (e.ref in balances or e.ref in reversed_parts):
            if e.ref in reversed_parts:
                root, restore, pair = reversed_parts[e.ref]
            else:
                root, restore, pair = e.ref, False, balances[e.ref]
            if e.amount > sum(pair) or (all(pair) and e.amount != sum(pair)):
                return hold('ambiguous_or_excess_reversal')
            temporary = min(pair[0], e.amount)
            taken = [temporary, e.amount - temporary]
            balance = balances[root]
            if not restore and (any(x > y for x, y in zip(taken, balance)) or
                                (all(balance) and e.amount != sum(balance))):
                return hold('ambiguous_or_excess_reversal')
            for i, value in enumerate(taken):
                if pair is not balance:
                    pair[i] -= value
                balance[i] += value if restore else -value
            reversed_parts[e.eid] = root, not restore, taken
        else:
            return hold('unlinked_or_unknown')
        temp = sum(p for p, _ in balances.values())
        rem = _net(scope, principal, [(scope, 'processed', f) for _, f in balances.values()])
        if rem < temp:
            return hold('excess_credit')
        state = 'PENDING' if temp else 'COVERED' if rem == 0 else 'OPEN'
        history.append(dict(state=state, remaining=rem, temporary=temp, net_credit=principal - rem + temp,
                            previous=history[-1]['event'] if history else None, event=e.eid, at=e.at,
                            linked=e.ref, kind=e.kind, seq=e.seq, amount=e.amount))
    return dict(**history[-1], reason=None, waiting_for=[], history=history, evidence=sorted(seen), action='review_only')
