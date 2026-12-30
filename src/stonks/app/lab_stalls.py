"""The stalled lab job alert (owner LAB1, P49, REQ-LAB-RUN-13).

A lab run has no hard wall-time limit. When a lab job's progress has not
moved for ``[production.health] stalled_lab_job_minutes`` (default 30),
its owner and the admins get one alert naming the last step that moved.
Nothing stops the job: the Lab and Jobs pages already show "Nothing has
moved for N min" with Cancel (REQ-LAB-PROG-8), and the console banner lists
it (``app/degraded.py``).

The ``lab_stalls`` scheduler job calls :func:`send_stall_alerts` every few
minutes. The notification's dedupe key is the job id, so each person gets
one alert per stalled job however often the check runs.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from stonks.app.degraded import LAB_JOB_KINDS
from stonks.app.jobs import JobStore, StalledJob
from stonks.logging import get_logger

__all__ = ["send_stall_alerts", "stall_events"]

_log = get_logger("stonks.app.lab_stalls")

#: Plain names of the job kinds people see.
_KIND_WORDS: dict[str, str] = {
    "lab_run": "lab run",
    "lab_sweep": "sweep",
    "backtest": "backtest",
    "studio_lab_run": "Studio lab run",
    "studio_backtest": "Studio backtest",
    "studio_lockbox": "final check",
}


def _minutes(seconds: float) -> int:
    return max(1, int(seconds // 60))


def stall_events(stalled: list[StalledJob], now: datetime) -> list[Any]:
    """The events for ``stalled`` jobs: one to the owner (when there is
    one) and one to the admins, sharing the job's dedupe key."""
    from stonks.notify.events import Audience, Event

    events: list[Any] = []
    for item in stalled:
        job = item.job
        quiet = _minutes((now - item.last_progress_at).total_seconds())
        kind = _KIND_WORDS.get(job.kind, job.kind.replace("_", " "))
        last = f" The last step that moved: {job.message}." if job.message else ""
        body = (
            f"Nothing has moved for {quiet} min ({job.progress:.0%} done).{last} It keeps "
            "running: cancel it on the Jobs page if it is stuck."
        )
        audiences = [Audience.admins()]
        if job.owner_id:
            audiences.insert(0, Audience.users(job.owner_id))
        events.extend(
            Event(
                category="system",
                level="warning",
                title=f"A {kind} has stalled",
                body=body,
                audience=audience,
                dedupe_key=f"lab_stall:{job.id}",
                deep_link=f"/ops/jobs?job={quote(str(job.id), safe='')}",
            )
            for audience in audiences
        )
    return events


def send_stall_alerts(
    state_path: str | Path,
    *,
    minutes: int,
    now: datetime,
    publish: Callable[[Any], Any] | None = None,
) -> int:
    """Alert on every lab job stalled for ``minutes``; the number of
    stalled jobs. A failed send is logged and never raises."""
    store = JobStore(state_path)
    stalled = store.stalled(LAB_JOB_KINDS, since=now - timedelta(minutes=minutes))
    if not stalled:
        return 0
    if publish is None:
        from stonks.notify.router import configured_router
        from stonks.store.state import SqliteState

        state = SqliteState(state_path)
        try:
            router = configured_router(state)
            _publish_all(router.publish, stall_events(stalled, now))
        finally:
            state.close()
    else:
        _publish_all(publish, stall_events(stalled, now))
    return len(stalled)


def _publish_all(publish: Callable[[Any], Any], events: list[Any]) -> None:
    for event in events:
        try:
            publish(event)
        except Exception as exc:
            _log.error("lab.stall_alert_failed", dedupe_key=event.dedupe_key, error=str(exc))
