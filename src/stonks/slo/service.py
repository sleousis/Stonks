"""The service level board: the result of the last 28 days and the calendar
quarter's error budget for every level (docs/slo.md)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from functools import cache
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

from stonks.app.serialize import UtcDatetime
from stonks.core.discovery import discover_instances
from stonks.slo.base import ServiceLevel, SloContext

if TYPE_CHECKING:
    from stonks.config import Settings

__all__ = [
    "ServiceLevelView",
    "ServiceLevelsView",
    "board",
    "quarter_bounds",
    "quarter_label",
    "registered_levels",
]

#: ``met`` the 28-day result reaches the target. ``below`` it does not, with
#: budget left. ``spent`` the quarter allows no more misses. ``no_data``
#: nothing was measured yet. ``off`` this install does not do it.
SloState = Literal["met", "below", "spent", "no_data", "off"]
SloUnit = Literal["sessions", "minutes", "alerts"]


class ServiceLevelView(BaseModel):
    key: str
    name: str
    #: The target in one sentence.
    promise: str
    #: The target share, 0 to 1.
    objective: float
    #: What ``good``, ``total`` and the budget count.
    unit: SloUnit
    state: SloState
    #: The share that was good over the window, null with nothing measured.
    result: float | None
    good: float
    total: float
    #: Share of this quarter's error budget used. Over 1 is overspent.
    budget_used: float | None
    #: Misses this quarter, and how many the target allows, in ``unit``.
    budget_missed: float
    budget_allowed: float


class ServiceLevelsView(BaseModel):
    checked_at: UtcDatetime
    window_days: int
    #: ``2026 Q4``: the quarter the budgets belong to.
    quarter: str
    levels: list[ServiceLevelView]


@cache
def registered_levels() -> tuple[ServiceLevel, ...]:
    found = discover_instances(
        "stonks.slo.levels",
        ServiceLevel,  # type: ignore[type-abstract]
        "key",
        skip=(),
        what="service level",
    )
    return tuple(sorted(found.values(), key=lambda lv: (lv.order, lv.key)))


def quarter_bounds(day: date) -> tuple[datetime, datetime]:
    first = 3 * ((day.month - 1) // 3) + 1
    year, month = (day.year + 1, 1) if first == 10 else (day.year, first + 3)
    return datetime(day.year, first, 1, tzinfo=UTC), datetime(year, month, 1, tzinfo=UTC)


def quarter_label(day: date) -> str:
    return f"{day.year} Q{(day.month - 1) // 3 + 1}"


def _read(level: ServiceLevel, ctx: SloContext) -> ServiceLevelView:
    objective = level.objective(ctx)

    def view(state: SloState, **measured: Any) -> ServiceLevelView:
        empty: dict[str, Any] = {
            "result": None,
            "good": 0.0,
            "total": 0.0,
            "budget_used": None,
            "budget_missed": 0.0,
            "budget_allowed": 0.0,
        }
        return ServiceLevelView(
            key=level.key,
            name=level.name,
            promise=level.promise(ctx),
            objective=objective,
            unit=level.unit,  # type: ignore[arg-type]
            state=state,
            **(empty | measured),
        )

    if level.off(ctx):
        return view("off")
    recent = level.measure(ctx, ctx.now - timedelta(days=ctx.config.window_days), ctx.now)
    start, end = quarter_bounds(ctx.now.astimezone(UTC).date())
    quarter = level.measure(ctx, start, ctx.now)
    if recent.share is None and quarter.share is None:
        return view("no_data")
    allowed = max(level.min_budget, (1 - objective) * (quarter.total + level.ahead(ctx, end)))
    used = quarter.bad / allowed if allowed else 0.0
    state: SloState = "met"
    if used > 1:
        state = "spent"
    elif recent.share is not None and recent.share < objective:
        state = "below"
    return view(
        state,
        result=recent.share,
        good=round(recent.good, 2),
        total=recent.total,
        budget_used=round(used, 4),
        budget_missed=round(quarter.bad, 2),
        budget_allowed=round(allowed, 2),
    )


def board(state: Any, settings: Settings, now: datetime) -> ServiceLevelsView:
    ctx = SloContext(state=state, settings=settings, now=now)
    return ServiceLevelsView(
        checked_at=now,
        window_days=ctx.config.window_days,
        quarter=quarter_label(now.astimezone(UTC).date()),
        levels=[_read(level, ctx) for level in registered_levels()],
    )
