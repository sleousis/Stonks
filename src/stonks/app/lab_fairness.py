"""The lab fairness cap (owner LAB3, REQ-LAB-PAR-5).

Each person runs at most ``[lab.fairness] max_running`` lab jobs at once
(default 2) and queues at most ``max_queued`` more (default 10), so one
person cannot fill the queue for everyone. Admins, service accounts and
jobs without an owner are exempt.

Two checks, both counted from the ``jobs`` table:

- :meth:`LabFairness.check_submit` refuses a new lab job when the person
  already has ``max_running + max_queued`` waiting or running (429
  ``lab_queue_full``, in words).
- :meth:`LabFairness.may_start` is the job runner's start gate: a person's
  lab job waits, still queued, while that person already runs
  ``max_running`` of them. The offload worker's claim applies the same rule
  (``lab/offload/queue.py``).

This is not a quota: it never counts a day's use, only work at once.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from typing import Any, ClassVar

from stonks.app.errors import AppError
from stonks.lab.governance import LAB_JOB_KINDS, LabFairnessSettings
from stonks.store.state import SqliteState

__all__ = ["LAB_JOB_KINDS", "LabFairness", "LabQueueFull", "active_jobs", "is_exempt"]

StateFactory = Callable[[], AbstractContextManager[SqliteState]]


class LabQueueFull(AppError):
    """A person already has as many lab jobs waiting and running as the
    fairness cap allows (HTTP 429)."""

    title = "Too Many Requests"
    code = "lab_queue_full"
    http_status: ClassVar[int] = 429

    def __init__(self, active: int, running: int, queued: int) -> None:
        super().__init__(
            f"you already have {active} lab jobs waiting or running, the most one person may "
            f"have ({running} running and {queued} waiting). Wait for one to finish, or cancel "
            "one, then start this again."
        )
        self.active = active


def is_exempt(state: SqliteState, owner_id: str | None) -> bool:
    """Admins, service accounts and ownerless work are not capped."""
    if not owner_id:
        return True
    rows = state.sql("SELECT role, kind FROM users WHERE id = ?", [owner_id])
    if not rows:
        return False
    return rows[0]["kind"] != "human" or rows[0]["role"] == "admin"


def active_jobs(
    state: SqliteState,
    owner_id: str,
    statuses: tuple[str, ...],
    job_kinds: Sequence[str] = LAB_JOB_KINDS,
) -> int:
    """How many jobs of ``job_kinds`` the person has in ``statuses``."""
    kinds = ", ".join("?" for _ in job_kinds)
    wanted = ", ".join("?" for _ in statuses)
    rows = state.sql(
        f"SELECT COUNT(*) AS n FROM jobs WHERE owner_id = ? AND kind IN ({kinds})"
        f" AND status IN ({wanted})",
        [owner_id, *job_kinds, *statuses],
    )
    return int(rows[0]["n"] or 0) if rows else 0


class LabFairness:
    def __init__(
        self, state_factory: StateFactory, settings: Callable[[], LabFairnessSettings]
    ) -> None:
        self._state_factory = state_factory
        self._settings = settings

    @contextmanager
    def _state(self) -> Iterator[SqliteState]:
        with self._state_factory() as state:
            yield state

    def check_submit(self, owner_id: str | None) -> None:
        """Raise :class:`LabQueueFull` when one more lab job would pass the
        person's cap of running plus queued jobs."""
        cfg = self._settings()
        with self._state() as state:
            if is_exempt(state, owner_id):
                return
            active = active_jobs(state, str(owner_id), ("queued", "running"))
        if active >= cfg.max_running + cfg.max_queued:
            raise LabQueueFull(active, cfg.max_running, cfg.max_queued)

    def may_start(self, kind: str, owner_id: str | None) -> bool:
        """Whether a queued lab job of ``owner_id`` may start now: always
        for other kinds and exempt people, else while the person runs fewer
        than ``max_running`` lab jobs."""
        if kind not in LAB_JOB_KINDS:
            return True
        with self._state() as state:
            if is_exempt(state, owner_id):
                return True
            running = active_jobs(state, str(owner_id), ("running",))
        return running < self._settings().max_running


def fairness_for(context: Any) -> LabFairness:
    """The cap over an :class:`~stonks.app.context.AppContext` (settings
    re-read on every check, so a console change applies at once)."""
    return LabFairness(context.state, lambda: context.settings.lab.fairness)
