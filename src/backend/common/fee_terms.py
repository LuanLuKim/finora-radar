"""Publication dates and explicit, same-rail amendment links. No fee arithmetic."""
from datetime import datetime


def instant(value: str | datetime) -> datetime:
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ValueError('contract timestamps require a UTC offset')
    return stamp


def replaced_ids(links: dict, active: set) -> set:
    """Walk from effective terms through known ancestors. Never break ties by arrival order."""
    replaced = set()
    for key in active:
        seen = {key}
        rail, received, previous = links[key]
        while previous is not None:
            if not received or previous not in links or previous in seen:
                raise ValueError('missing receipt, unknown or circular amendment')
            other, earlier, parent = links[previous]
            if other != rail or (earlier is not None and instant(earlier) > instant(received)):
                raise ValueError('amendment outside its rail or received before its predecessor')
            seen.add(previous)
            replaced.add(previous)
            received, previous = earlier, parent
    return replaced
