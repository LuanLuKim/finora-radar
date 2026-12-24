"""One clean-stopping daemon thread per recurring job of the application process."""
from __future__ import annotations

import logging
from threading import Event, Thread

_LOG = logging.getLogger(__name__)


def run_every(name, seconds, job, *, first=None, join=1):
    """Call ``job(stopping)`` after ``first`` seconds, then every ``seconds``. Returns the stop function.

    A long job must check ``stopping`` before it commits. One failed run never ends the thread.
    """
    stopping = Event()

    def run():
        wait = seconds if first is None else first
        while not stopping.wait(wait):
            wait = seconds
            try:
                job(stopping)
            except Exception as exc:
                _LOG.warning('%s unavailable: %s', name, type(exc).__name__)

    thread = Thread(target=run, name=name, daemon=True)
    thread.start()

    def stop():
        stopping.set()
        thread.join(timeout=join)

    return stop
