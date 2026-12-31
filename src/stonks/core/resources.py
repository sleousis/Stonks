"""Work that ended because the machine ran short, not because it was wrong.
Standard library only."""

from __future__ import annotations

#: What everyone reads when a job ended this way.
WORKERS_LOST_MESSAGE = (
    "The computer ran short of memory and stopped the run's worker processes. "
    "This says nothing about the strategy. Try again when less is running, or test fewer "
    "tickers or a shorter window."
)


class WorkersLost(RuntimeError):
    """The worker processes were ended by the system twice in a row, which
    nearly always means that memory ran out. The work has no result, and
    nothing was learned about what it tested."""
