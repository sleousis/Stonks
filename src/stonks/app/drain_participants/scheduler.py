"""The in-process scheduler (CD-44, CD-68): starts no run while draining; due
fires stay due and run after the drain is lifted or after the start
(catch-up). A run at work is waited for. One that only waits, for a job the
drain holds or for its next retry, gives way and starts again afterwards."""

from __future__ import annotations

from typing import Any, Literal

from stonks.app.drain_participants._base import BaseParticipant
from stonks.autodeploy.contract import DrainItem, DrainStatus


class SchedulerParticipant(BaseParticipant):
    name = "scheduler"

    def __init__(self, schedule: Any) -> None:
        self.schedule = schedule

    def begin(self, drain: DrainStatus, *, long_jobs: Literal["wait", "checkpoint"]) -> None:
        for scheduler in self.schedule.schedulers():
            scheduler.hold()

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        out: list[DrainItem] = []
        for scheduler in self.schedule.schedulers():
            # The running ones first: a run that pauses between the two reads
            # shows twice, never not at all.
            if scheduler.running is not None:
                out.append(
                    DrainItem(
                        participant=self.name,
                        kind="scheduled_run",
                        label=f"scheduled job {scheduler.running}",
                        state="busy",
                        policy="wait",
                    )
                )
            out.extend(
                DrainItem(
                    participant=self.name,
                    kind="scheduled_run",
                    label=f"scheduled job {due.spec.name}",
                    state="parked",
                    policy="rerun",
                    since=due.paused.at,
                )
                for due in scheduler.paused
            )
        return out

    def lift(self) -> None:
        for scheduler in self.schedule.schedulers():
            scheduler.release()


def build(services: Any) -> SchedulerParticipant:
    return SchedulerParticipant(services.schedule)
