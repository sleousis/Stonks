"""The daily ``slo_report`` job: a spent error budget warns the admins once a
quarter per level, and the results go out once a week (REQ-QUAL-OBS-8). It
warns only. Nothing blocks a release or a trade."""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.slo.service import ServiceLevelsView, ServiceLevelView, board
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.config import Settings

__all__ = ["run_job", "spent_event", "weekly_event"]

_log = get_logger("stonks.slo.job")


def _pct(share: float) -> str:
    # Rounded down, so a missed target never reads as met.
    return f"{math.floor(share * 1000 + 1e-6) / 10:g}%"


def spent_event(level: ServiceLevelView, quarter: str) -> Event:
    return Event(
        category="system",
        level="warning",
        title=f"Error budget spent: {level.name[0].lower()}{level.name[1:]}",
        body=(
            f"{level.promise} The target is {_pct(level.objective)},"
            f" and {quarter} allows no more misses."
        ),
        audience=Audience.admins(),
        dedupe_key=f"slo:spent:{level.key}:{quarter.replace(' ', '')}",
        deep_link="/health/service-levels",
    )


def weekly_event(view: ServiceLevelsView) -> Event | None:
    """Every measured level's result, None with nothing measured."""
    parts = [f"{v.name} {_pct(v.result)}" for v in view.levels if v.result is not None]
    if not parts:
        return None
    year, week, _ = view.checked_at.astimezone(UTC).isocalendar()
    missed = sum(v.state in ("below", "spent") for v in view.levels)
    return Event(
        category="system",
        level="info",
        title=(
            f"Service levels: {missed} under target"
            if missed
            else "Service levels: every target met"
        ),
        body=f"Last {view.window_days} days: {', '.join(parts)}.",
        audience=Audience.admins(),
        dedupe_key=f"slo:weekly:{year}-W{week:02d}",
        deep_link="/health/service-levels",
    )


def run_job(
    settings: Settings, now: datetime, *, publish: Callable[[Event], Any] | None = None
) -> tuple[Literal["succeeded", "skipped"], dict[str, Any]]:
    if not settings.slo.enabled:
        return "skipped", {"reason": "off"}
    from stonks.notify.router import configured_router

    with SqliteState(settings.state.path) as state:
        view = board(state, settings, now)
        weekly = weekly_event(view)
        if weekly is None:
            return "skipped", {"reason": "no_data"}
        spent = [v for v in view.levels if v.state == "spent"]
        send = publish if publish is not None else configured_router(state).publish
        for event in [*(spent_event(v, view.quarter) for v in spent), weekly]:
            # The router's dedupe window may be shorter than a quarter.
            sent = state.sql(
                "SELECT 1 FROM notification_outbox WHERE dedupe_key = ? LIMIT 1",
                [event.dedupe_key],
            )
            if not sent:
                send(event)
    _log.info("slo.report", quarter=view.quarter, spent=[v.key for v in spent])
    return "succeeded", {
        "quarter": view.quarter,
        "results": {v.key: v.result for v in view.levels},
        "spent": [v.key for v in spent],
    }
