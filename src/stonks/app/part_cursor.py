"""Where a ``checkpoint`` job stopped for a restart (REQ-OPS-CD-48).

An ingest, an ensure or a calendar refresh that the drain asks to park ends
its run after the ticker in hand, so each part of the job is one
``ingest_runs`` row. The job's row then keeps this cursor
(``jobs.resume_json``): the tickers done, the tickers left and the counts so
far. After the start the job runs the tickers left only, and its result adds
the parts up.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Protocol, Self

from pydantic import BaseModel, ValidationError

from stonks.app.jobs import JobContext, JobParked

__all__ = ["PartCursor", "park_asked"]


class _Part(Protocol):
    """One finished part: an ``ingest_runs`` row and what it left."""

    @property
    def run_id(self) -> int: ...
    @property
    def tickers_ok(self) -> int: ...
    @property
    def tickers_failed(self) -> int: ...
    @property
    def left(self) -> tuple[str, ...]: ...


class PartCursor(BaseModel):
    #: Asked for already, loaded or failed. A failed ticker is not asked for
    #: again: the job reports it, as a job without a restart does.
    tickers_done: list[str] = []
    tickers_left: list[str] = []
    tickers_ok: int = 0
    tickers_failed: int = 0
    run_ids: list[int] = []
    #: What else the job needs to go on (the window it pinned, the report so
    #: far), kept by the job's own service.
    state: dict[str, Any] = {}

    @classmethod
    def of(cls, job: JobContext | None) -> Self | None:
        """The cursor ``job`` left before a restart, else ``None``. One this
        release cannot read starts the job again from the beginning."""
        data = job.resume if job is not None else None
        if not isinstance(data, dict):
            return None
        try:
            return cls.model_validate(data)
        except ValidationError:
            return None

    def add(self, asked: Sequence[str], part: _Part) -> Self:
        """This cursor after one more part over ``asked``."""
        left = list(part.left)
        waiting = set(left)
        done = [ticker for ticker in asked if ticker not in waiting]
        return self.model_copy(
            update={
                "tickers_done": [*self.tickers_done, *done],
                "tickers_left": left,
                "tickers_ok": self.tickers_ok + part.tickers_ok,
                "tickers_failed": self.tickers_failed + part.tickers_failed,
                "run_ids": [*self.run_ids, part.run_id],
            }
        )

    def park_if_left(self) -> None:
        """Raise :class:`JobParked` with this cursor when tickers are left."""
        if self.tickers_left:
            raise JobParked(self.model_dump(mode="json"))

    @property
    def status(self) -> str:
        """The job's status over every part: ``ok``, ``partial`` or ``error``."""
        if not self.tickers_failed:
            return "ok"
        return "partial" if self.tickers_ok else "error"


def park_asked(job: JobContext | None) -> Callable[[], bool] | None:
    """The ``stop`` hook of an ingest run inside ``job`` (``None`` outside a
    job: such a run always goes to its end)."""
    return None if job is None else (lambda: job.park_requested)
