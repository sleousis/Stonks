"""What a lab request may ask for, checked the same way on every route.

The API, the MCP tools and the shell all start lab runs and sweeps. Each of
them asks the functions here before any work starts, so a request that the
app refuses is refused in the shell too, in the same words. They raise
:class:`~stonks.app.errors.ValidationError`.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date
from typing import Any

from stonks.app.errors import ValidationError
from stonks.core.interval import Interval
from stonks.lab.governance import check_request_limits, check_sweep_limits

#: Opens the lake for one read. A shell command that holds it already gives
#: ``lambda: nullcontext(lake)``.
OpenLake = Callable[[], AbstractContextManager[Any]]


def parse_interval(code: str) -> Interval:
    try:
        return Interval.parse(code)
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"invalid interval {code!r}: {exc}") from None


def refuse_over_limits(
    settings: Any, request: Any, open_lake: OpenLake, *, ranking: bool = False
) -> None:
    """REQ-LAB-PERF-1: a request over ``[lab.limits]`` (tickers, and window
    per interval). A stored universe counts its members over the window.
    ``ranking``: the strategy ranks its universe, so daily bars take more
    tickers (owner LEAD8)."""
    interval = parse_interval(request.interval)
    n = len(getattr(request, "universe", None) or [])
    universe_id = getattr(request, "universe_id", None)
    if universe_id is not None:
        with open_lake() as lake:
            n = max(n, len(lake.members_between(universe_id, request.start, request.end)))
    try:
        check_request_limits(
            settings.lab.limits,
            intraday=interval.is_intraday,
            start=request.start,
            end=request.end,
            n_tickers=n,
            ranking=ranking,
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from None


def refuse_empty_window(request: Any, open_lake: OpenLake, *, today: date) -> None:
    """REQ-LAB-RUN-14: a window that ends in the future, or one the lake
    holds no priced bar of for the run's tickers. A run that fetches missing
    data first (``ensure_data``) skips the lake check."""
    if request.end > today:
        raise ValidationError(
            f"the window ends on {request.end}, which is in the future (today is "
            f"{today}): pick an end on or before today"
        )
    if getattr(request, "ensure_data", False):
        return
    interval = parse_interval(request.interval)
    tickers = list(getattr(request, "universe", None) or [])
    with open_lake() as lake:
        universe_id = getattr(request, "universe_id", None)
        if universe_id is not None:
            tickers += lake.members_between(universe_id, request.start, request.end)
        coverage = lake.bar_coverage(sorted(set(tickers)), interval, request.start, request.end)
    priced = 0 if coverage.empty else int(coverage["n_window"].to_numpy().sum())
    if priced == 0:
        raise ValidationError(
            f"the lake has no priced {interval} bars for these tickers between "
            f"{request.start} and {request.end}: ingest prices for the window first, "
            "or turn on ensure_data to fetch them"
        )


def refuse_run(
    settings: Any, request: Any, open_lake: OpenLake, *, ranking: bool, today: date
) -> None:
    """Both checks of one lab run."""
    refuse_over_limits(settings, request, open_lake, ranking=ranking)
    refuse_empty_window(request, open_lake, today=today)


def refuse_big_sweep(settings: Any, request: Any, open_lake: OpenLake) -> list[str]:
    """More strategies or tickers than one sweep takes, on top of
    :func:`refuse_over_limits`. Returns the class paths it would run."""
    from stonks.app.sweep import plan_sweep

    tickers = list(request.universe)
    if request.universe_id is not None:
        with open_lake() as lake:
            tickers = lake.members_between(request.universe_id, request.start, request.end)
    classes = sorted({t.class_path for t in plan_sweep(["X"], request.strategies, request.exclude)})
    try:
        check_sweep_limits(settings.lab.limits, n_strategies=len(classes), n_tickers=len(tickers))
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    return classes
