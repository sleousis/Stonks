"""One retrain per strategy at a time (REQ-STRAT-LIM-5).

The lake allows one writing process, so every retrain of a state database
runs in the process that holds the lake: a lock in memory covers the job
runner's workers, the scheduler and a direct call alike, and a crash never
leaves one behind.
"""

from __future__ import annotations

import threading
from collections.abc import Generator, Iterable
from contextlib import contextmanager

__all__ = ["claim_retrains"]

_guard = threading.Lock()
_held: set[tuple[str, str]] = set()


@contextmanager
def claim_retrains(scope: str, strategy_ids: Iterable[str]) -> Generator[frozenset[str]]:
    """Claim ``strategy_ids`` of the state database ``scope`` for the block
    and yield the ones that were free. A strategy someone else is
    retraining is left out, never waited for."""
    with _guard:
        mine = frozenset(sid for sid in set(strategy_ids) if (scope, sid) not in _held)
        _held.update((scope, sid) for sid in mine)
    try:
        yield mine
    finally:
        with _guard:
            _held.difference_update((scope, sid) for sid in mine)
