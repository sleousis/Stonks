"""The in-process scheduler (CD-44): starts no run while draining; due fires
stay due and run after the drain is lifted or after the start (catch-up)."""

from __future__ import annotations

from typing import Any, Literal

from stonks.app.drain_participants._base import BaseParticipant
from stonks.autodeploy.contract import DrainItem, DrainStatus


class SchedulerParticipant(BaseParticipant):
    name = "scheduler"

    def __init__(self, schedule: Any) -> None:
        self.schedule = schedule

    def _scheduler(self) -> Any:
        handle = getattr(self.schedule, "handle", None)
        return getattr(handle, "scheduler", None)

    def begin(self, drain: DrainStatus, *, long_jobs: Literal["wait", "checkpoint"]) -> None:
        scheduler = self._scheduler()
        if scheduler is not None:
            scheduler.hold()

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        scheduler = self._scheduler()
        if scheduler is None or scheduler.running is None:
            return []
        return [
            DrainItem(
                participant=self.name,
                kind="scheduled_run",
                label=f"scheduled job {scheduler.running}",
                state="busy",
                policy="wait",
            )
        ]

    def lift(self) -> None:
        scheduler = self._scheduler()
        if scheduler is not None:
            scheduler.release()


def build(services: Any) -> SchedulerParticipant:
    return SchedulerParticipant(services.schedule)
