"""The earliest dates on the path to real money (REQ-LEAD-START-1).

Each gate of the path is a count of sessions: paper days, the approval
check's own paper count, sessions at the read-only gateway and sessions at
broker paper. From today's progress the earliest possible date of each gate
is the session that ends the count, counted in sessions of the portfolio's
exchange. The first real order goes out at the session after the gate into
``live_small``.

The approval check's paper count is the one the check itself uses
(:func:`stonks.production.golive.required_paper_days`): the longer of 63
days and the minimum track record at the strategy's own Sharpe ratio, at
most 252. A strategy with a higher Sharpe ratio needs fewer days.

Everything is worked out from what the ledger holds now, so a clean count
that restarts or a Sharpe ratio that changes moves the dates the same day.
The dates are the earliest possible ones: a person who waits, a dirty
session or a stage moved up late pushes them back.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from stonks.production.live.settings import StageGateSettings
from stonks.production.live.stages import PRACTICE, LiveStage, stage_index
from stonks.scheduling.calendar import MarketCalendar


@dataclass(frozen=True)
class StrategyPaper:
    """One followed strategy as the approval check counts it."""

    strategy_id: str
    #: Paper days the approval check has counted so far.
    days: int
    #: Paper days the approval check asks of this strategy.
    need: int
    #: Already approved (``active``): its count is behind it.
    active: bool

    @property
    def left(self) -> int:
        return 0 if self.active else max(self.need - self.days, 0)


@dataclass(frozen=True)
class PathTimeline:
    """What the dates are counted from."""

    strategies: tuple[StrategyPaper, ...]
    calendar: MarketCalendar


@dataclass(frozen=True)
class PathDates:
    #: Sessions from today until each gate, by path item key. A done item
    #: is left out.
    sessions: Mapping[str, int]
    #: The earliest date of each gate, by path item key.
    due: Mapping[str, date]
    #: Sessions from today until the first real order.
    first_real_order_sessions: int | None
    #: The earliest date of the first real order (``None``: real money
    #: already trades).
    first_real_order: date | None


def stage_left(metrics: Mapping[str, Any], need: int, clean_need: int) -> int:
    """Sessions still needed in the current stage: the session count and
    the clean streak both have to reach their need, and a dirty session
    restarts the streak."""
    sessions = int(metrics.get("sessions") or 0)
    streak = int(metrics.get("clean_streak") or 0)
    return max(need - sessions, clean_need - streak, 0)


def path_sessions(
    *,
    stage: LiveStage,
    fewest_paper_days: int,
    strategies: Sequence[StrategyPaper],
    metrics: Mapping[str, Any],
    settings: StageGateSettings,
) -> tuple[dict[str, int], int | None]:
    """Sessions from today until each gate not passed yet, and until the
    first real order (``None`` once real money trades)."""
    here = stage_index(stage)
    out: dict[str, int] = {}
    gate1 = 0
    if here < stage_index("gateway_readonly"):
        paper = max(settings.min_paper_days - fewest_paper_days, 0)
        golive = max((s.left for s in strategies), default=0)
        if paper:
            out["paper_days"] = paper
        if golive:
            out["go_live"] = golive
        gate1 = max(paper, golive)
        out["stage_gateway_readonly"] = gate1
    gateway = settings.min_gateway_readonly_sessions
    gate2 = gate1
    if here <= stage_index("gateway_readonly"):
        left = (
            stage_left(metrics, gateway, gateway)
            if stage == "gateway_readonly"
            else max(gateway, 0)
        )
        gate2 = gate1 + left
        out["stage_broker_paper"] = gate2
    if here <= stage_index("broker_paper"):
        need, clean = settings.min_broker_paper_sessions, settings.broker_paper_clean_sessions
        left = (
            stage_left(metrics, need, clean)
            if stage in ("broker_paper", PRACTICE)
            else max(need, clean)
        )
        gate3 = gate2 + left
        if left:
            out["broker_paper_sessions"] = gate3
        out["stage_live_small"] = gate3
        # the gate passes after the session that ends the count, and the
        # first real order goes out before the next open
        return out, gate3 + 1
    return out, None


def nth_session(calendar: MarketCalendar, today: date, n: int) -> date:
    """The ``n``-th session after ``today`` (``n`` = 0: today)."""
    if n <= 0:
        return today
    end = today + timedelta(days=n * 2 + 30)
    sessions = [s.date for s in calendar.sessions(today + timedelta(days=1), end)]
    while len(sessions) < n:  # a long holiday stretch: look further
        end += timedelta(days=n + 30)
        sessions = [s.date for s in calendar.sessions(today + timedelta(days=1), end)]
    return sessions[n - 1]


def path_dates(
    *,
    stage: LiveStage,
    fewest_paper_days: int,
    timeline: PathTimeline,
    metrics: Mapping[str, Any],
    settings: StageGateSettings,
    today: date,
) -> PathDates:
    counts, first = path_sessions(
        stage=stage,
        fewest_paper_days=fewest_paper_days,
        strategies=timeline.strategies,
        metrics=metrics,
        settings=settings,
    )
    cal = timeline.calendar
    due = {key: nth_session(cal, today, n) for key, n in counts.items()}
    return PathDates(
        sessions=counts,
        due=due,
        first_real_order_sessions=first,
        first_real_order=None if first is None else nth_session(cal, today, first),
    )
