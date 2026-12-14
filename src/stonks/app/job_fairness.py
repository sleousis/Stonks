"""The per-person cap of heavy jobs outside the lab (REQ-QUAL-RES-14).

Lab jobs have their own cap (``app/lab_fairness.py``). The other heavy work
a person starts (fetching a universe's bars, refreshing it, an account
export, a factor tear sheet, a signal check) registers with
``fair_share=True``. One person has at most ``[jobs] max_heavy_per_person``
of those waiting or running, so nobody fills the lake write lane or the
general pool for everyone else. One more is refused with a plain sentence
(429 ``heavy_queue_full``). Admins, service accounts and work without an
owner are exempt.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import ClassVar

from stonks.app.errors import AppError
from stonks.app.lab_fairness import active_jobs, is_exempt
from stonks.store.state import SqliteState

StateFactory = Callable[[], AbstractContextManager[SqliteState]]


class HeavyQueueFull(AppError):
    """A person already has as many heavy jobs waiting and running as one
    person may have (HTTP 429)."""

    title = "Too Many Requests"
    code = "heavy_queue_full"
    http_status: ClassVar[int] = 429

    def __init__(self, active: int, limit: int) -> None:
        super().__init__(
            f"you already have {active} data or export jobs waiting or running, and one person "
            f"may have {limit}. Wait for one to finish, or cancel one, then start this again."
        )
        self.active = active


class HeavyJobCap:
    """The job runner's submit gate over its ``fair_share`` kinds."""

    def __init__(
        self,
        state_factory: StateFactory,
        kinds: Callable[[], list[str]],
        limit: Callable[[], int],
    ) -> None:
        self._state_factory = state_factory
        self._kinds = kinds
        self._limit = limit

    def check(self, kind: str, owner_id: str | None) -> None:
        """Raise :class:`HeavyQueueFull` when one more ``kind`` job would
        pass the person's cap. 0 turns the cap off."""
        limit = self._limit()
        kinds = self._kinds()
        if limit <= 0 or kind not in kinds:
            return
        with self._state_factory() as state:
            if is_exempt(state, owner_id):
                return
            active = active_jobs(state, str(owner_id), ("queued", "running"), kinds)
        if active >= limit:
            raise HeavyQueueFull(active, limit)
