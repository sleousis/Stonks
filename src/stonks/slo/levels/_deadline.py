"""Scheduled jobs that must finish by their deadline (``deadline_minutes``)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import ClassVar

from stonks.scheduling.config import JobConfig
from stonks.scheduling.jobs import build_trigger
from stonks.scheduling.runs import DONE_STATUSES, MANUAL_PREFIX
from stonks.scheduling.triggers import Fire
from stonks.slo.base import ServiceLevel, SloContext, Tally


def _iso(when: datetime) -> str:
    # The fixed format scheduled_runs stores, so text comparison is by time.
    return when.astimezone(UTC).isoformat(timespec="microseconds")


class DeadlineLevel(ServiceLevel):
    """A fire is good when a run for its day finished by the deadline,
    ``succeeded`` or with nothing to do. A run by hand in time counts."""

    unit = "sessions"
    action: ClassVar[str]

    def jobs(self, ctx: SloContext) -> list[JobConfig]:
        return [
            j
            for j in ctx.settings.scheduler.jobs
            if j.action == self.action and j.enabled and j.deadline_minutes
        ]

    def off(self, ctx: SloContext) -> bool:
        return not ctx.settings.scheduler.enabled or not self.jobs(ctx)

    def measure(self, ctx: SloContext, start: datetime, end: datetime) -> Tally:
        total = Tally()
        for job in self.jobs(ctx):
            total += self._measure(ctx, job, start, end)
        return total

    def _measure(self, ctx: SloContext, job: JobConfig, start: datetime, end: datetime) -> Tally:
        first = ctx.state.sql(
            "SELECT MIN(scheduled_for) AS m FROM scheduled_runs"
            f" WHERE job_name = ? AND run_key NOT LIKE '{MANUAL_PREFIX}%'",
            [job.name],
        )[0]["m"]
        if first is None:
            return Tally()
        deadline = timedelta(minutes=job.deadline_minutes or 0)
        since = max(start, datetime.fromisoformat(first) - timedelta(microseconds=1))
        fires = build_trigger(job.trigger).fires_between(since, min(end, ctx.now - deadline))
        if not fires:
            return Tally()
        done = self._finished(ctx, job, fires[0].scheduled_for)
        good = sum(_in_time(done.get(f.as_of.isoformat(), []), f, deadline) for f in fires)
        return Tally(good, len(fires))

    def _finished(
        self, ctx: SloContext, job: JobConfig, since: datetime
    ) -> dict[str, list[datetime]]:
        """When the job's good runs finished, by the day they were for."""
        rows = ctx.state.sql(
            "SELECT as_of, status, finished_at, detail_json FROM scheduled_runs"
            " WHERE job_name = ? AND scheduled_for >= ? AND finished_at IS NOT NULL",
            [job.name, _iso(since)],
        )
        done: dict[str, list[datetime]] = {}
        for r in rows:
            if r["status"] not in DONE_STATUSES or _parked(r["detail_json"]):
                continue
            done.setdefault(str(r["as_of"]), []).append(datetime.fromisoformat(r["finished_at"]))
        return done

    def ahead(self, ctx: SloContext, end: datetime) -> float:
        # From the first fire not judged yet, so the quarter adds up.
        return float(
            sum(
                len(
                    build_trigger(j.trigger).fires_between(
                        ctx.now - timedelta(minutes=j.deadline_minutes or 0), end
                    )
                )
                for j in self.jobs(ctx)
            )
        )

    def deadline_minutes(self, ctx: SloContext) -> int:
        return next((j.deadline_minutes or 0 for j in self.jobs(ctx)), 60)


def _in_time(finishes: list[datetime], fire: Fire, deadline: timedelta) -> bool:
    return any(fire.scheduled_for <= at <= fire.scheduled_for + deadline for at in finishes)


def _parked(detail: str | None) -> bool:
    """A run put off by a restart did not happen yet."""
    if not detail:
        return False
    try:
        return json.loads(detail).get("reason") == "paused_for_restart"
    except (ValueError, AttributeError):
        return False
