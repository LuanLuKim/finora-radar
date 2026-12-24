"""Process-local serialization for merchant-scoped state changes."""
from threading import RLock

_LOCKS = tuple(RLock() for _ in range(32))

def merchant_lock(merchant_id: str) -> RLock:
    return _LOCKS[hash(merchant_id) % len(_LOCKS)]
