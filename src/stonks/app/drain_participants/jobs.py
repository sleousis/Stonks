"""Background jobs (CD-43, CD-46 to CD-49): new jobs are held, checkpoint
and rerun jobs park at their next safe point, ``wait`` jobs (lab runs,
backtests, ticks) run to their end while the drain waits."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from stonks.app.drain_participants._base import BaseParticipant
from stonks.autodeploy.contract import DrainItem, DrainStatus
from stonks.core.clock import SYSTEM_CLOCK


def _label(kind: str) -> str:
    return kind.replace("_", " ")


def _eta(job: Any) -> datetime | None:
    """When a running job should end, from its progress (CD-59): the time
    left counted from its last move. ``None`` when it gives no estimate."""
    seconds = getattr(job, "eta_seconds", None)
    if seconds is None:
        return None
    moved = getattr(job, "updated_at", None) or SYSTEM_CLOCK.now()
    return moved + timedelta(seconds=float(seconds))


class JobsParticipant(BaseParticipant):
    name = "jobs"

    def __init__(self, runner: Any, state: Any) -> None:
        self.runner = runner
        self._state = state

    def begin(self, drain: DrainStatus, *, long_jobs: Literal["wait", "checkpoint"]) -> None:
        self.runner.hold()
        self.runner.request_park(long_jobs=long_jobs)

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        out: list[DrainItem] = []
        for job, policy, _cancellable in self.runner.running_local():
            out.append(
                DrainItem(
                    participant=self.name,
                    kind=job.kind,
                    label=f"{_label(job.kind)} {job.id[-6:]}",
                    state="busy",
                    policy=policy,
                    owner=job.owner_id,
                    job_id=job.id,
                    since=job.started_at,
                    eta=_eta(job),
                )
            )
        since = drain.started_at.isoformat(timespec="microseconds")
        with self._state() as state:
            rows = state.sql(
                "SELECT id, kind, owner_id, held_at, parked_at FROM jobs WHERE status = 'queued'"
                " AND executor = 'local' AND (held_at >= ? OR parked_at >= ?)"
                " ORDER BY created_at",
                [since, since],
            )
        for row in rows:
            parked = row["parked_at"] is not None and row["parked_at"] >= since
            out.append(
                DrainItem(
                    participant=self.name,
                    kind=row["kind"],
                    label=f"{_label(row['kind'])} {row['id'][-6:]}",
                    state="parked" if parked else "held",
                    policy=self.runner.restart_policy(row["kind"]),
                    owner=row["owner_id"],
                    job_id=row["id"],
                    since=datetime.fromisoformat(row["parked_at"] if parked else row["held_at"]),
                )
            )
        return out

    def lift(self) -> None:
        self.runner.release_held(paused_only=True)


def build(services: Any) -> JobsParticipant:
    return JobsParticipant(services.runner, services.context.state)
