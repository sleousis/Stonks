"""A replay of the last sessions before a book starts, restarts or moves up
a stage (roadmap 23.15).

Each strategy is asked for its view on every ticker of the universe it can
trade, on each of the last ``sessions`` sessions the lake has bars for, read
point in time (P12). The replay only asks whether the strategy works:

- it **blocks** when a strategy made no decision at all (every answer was
  "no view"), when every call raised, when it did not load, or when it could
  not go on at all (its sandbox worker stopped, its model is not installed):
  the trading run could not score it either;
- a few errors, or views that would have lost money, never block. The
  replay never reads prices after a session and never looks at profit or
  loss, so it cannot turn into "only start after a good week".

``passed`` is ``None`` (shown, not blocking) when there is nothing to
replay: no universe, no strategy, no sessions in the lake, or the replay
switched off (``[production.live.replay] enabled = false``).

The replay has a time limit (``time_limit_seconds``, REQ-ACCT-OPS-4). It
looks at the clock before each strategy and each call, and past the limit
it stops and blocks with :data:`REPLAY_TIMEOUT`, so a slow lake or a slow
strategy never holds a switch to approve or auto open.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pandas as pd

from stonks.core.interval import Interval
from stonks.logging import get_logger
from stonks.production.live.settings import ReplaySettings
from stonks.store.bars import prices_relation
from stonks.store.pit import PitSession
from stonks.strategies._common import strategy_view
from stonks.strategies.soft_fail import is_ticker_failure

_log = get_logger("stonks.production.live.replay")

#: Why there is nothing to replay (shown, never blocking).
NO_STRATEGY = "nothing to replay before a strategy trades here"
NO_PRICES = "no prices to replay yet"
#: The blocker of a replay that passed its time limit (REQ-ACCT-OPS-4).
REPLAY_TIMEOUT = "replay took too long, try again"
#: The clock the time limit reads (a seam for tests).
_monotonic = time.monotonic


@dataclass(frozen=True)
class StrategyReplay:
    strategy_id: str
    sessions: int = 0
    #: ``estimate_return`` calls made (tickers it can trade x sessions).
    calls: int = 0
    #: Answers with a view (any number, a negative one too).
    decisions: int = 0
    errors: int = 0
    load_error: str | None = None
    #: The first error seen, for the person reading the report.
    first_error: str | None = None
    #: The error that ended the strategy's replay: not about one ticker, so
    #: no later call was made.
    stopped: str | None = None

    @property
    def blocker(self) -> str | None:
        if self.load_error is not None:
            return f"{self.strategy_id} did not load: {self.load_error}"
        if self.stopped is not None:
            return f"{self.strategy_id}: it could not go on ({self.stopped})"
        if self.calls and self.errors == self.calls:
            return (
                f"{self.strategy_id}: every call failed in the last {self.sessions} sessions"
                f" ({self.first_error})"
            )
        if self.decisions == 0:
            return f"{self.strategy_id}: no decision in the last {self.sessions} sessions"
        return None


@dataclass(frozen=True)
class ReplayReport:
    sessions: tuple[date, ...] = ()
    strategies: tuple[StrategyReplay, ...] = ()
    #: ``None``: nothing to replay (not blocking).
    passed: bool | None = None
    detail: str = ""
    universe_size: int = 0
    notes: tuple[str, ...] = field(default=())
    #: The replay passed its time limit and stopped (REQ-ACCT-OPS-4).
    timed_out: bool = False

    def blockers(self) -> list[str]:
        if self.timed_out:
            return [REPLAY_TIMEOUT]
        return [b for s in self.strategies if (b := s.blocker) is not None]

    def as_dict(self) -> dict[str, Any]:
        return {
            "sessions": [d.isoformat() for d in self.sessions],
            "passed": self.passed,
            "detail": self.detail,
            "timed_out": self.timed_out,
            "universe_size": self.universe_size,
            "strategies": [
                {
                    "strategy_id": s.strategy_id,
                    "sessions": s.sessions,
                    "calls": s.calls,
                    "decisions": s.decisions,
                    "errors": s.errors,
                    "load_error": s.load_error,
                    "blocker": s.blocker,
                }
                for s in self.strategies
            ],
        }


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def recent_sessions(lake: Any, universe: Sequence[str], as_of: date, n: int) -> list[date]:
    """The last ``n`` days on or before ``as_of`` with a daily bar for any
    ticker of ``universe``, oldest first."""
    df = lake.sql(
        f"SELECT DISTINCT date FROM {prices_relation(lake, universe)}"
        " WHERE ticker = ANY(?) AND date <= ?"
        " ORDER BY date DESC LIMIT ?",
        [list(universe), as_of, n],
    )
    return sorted(date.fromisoformat(pd.Timestamp(d).strftime("%Y-%m-%d")) for d in df["date"])


def replay_strategies(
    lake: Any,
    loaders: Mapping[str, Callable[[], Any]],
    universe: Sequence[str],
    as_of: date,
    *,
    sessions: int,
    time_limit: float | None = None,
    listed: Sequence[str] | None = None,
) -> ReplayReport:
    """Replay ``loaders`` (strategy id to a loader) over the last
    ``sessions`` sessions on or before ``as_of``, stopping with a blocking
    report once ``time_limit`` seconds have passed. ``listed`` are the names
    a strategy that ranks sees, as in the trading run (REQ-PORT-TICK-25):
    the universe when left out."""
    started = _monotonic()

    def too_long() -> bool:
        return time_limit is not None and _monotonic() - started > time_limit

    tickers = list(dict.fromkeys(universe))
    if not loaders or not tickers:
        what = NO_STRATEGY if not loaders else NO_PRICES
        return ReplayReport(passed=None, detail=what)
    days = recent_sessions(lake, tickers, as_of, sessions)
    if not days:
        return ReplayReport(passed=None, detail=NO_PRICES)
    classes = lake.get_asset_classes(tickers)
    pit = PitSession(lake, listed=tickers if listed is None else listed)
    results: list[StrategyReplay] = []
    for sid, load in loaders.items():
        if too_long():
            return _timed_out(days, results, len(tickers))
        try:
            strategy = load()
            views = {
                d: strategy_view(pit, strategy, d, decision_interval=Interval.DAY_1) for d in days
            }
        except Exception as exc:
            results.append(StrategyReplay(sid, load_error=str(exc) or type(exc).__name__))
            continue
        allowed = set(getattr(strategy, "applicable_asset_classes", ("equity",)))
        mine = [t for t in tickers if classes.get(t) in allowed]
        calls = decisions = errors = 0
        first_error: str | None = None
        stopped: str | None = None
        for day in days:
            for ticker in mine:
                if too_long():
                    return _timed_out(days, results, len(tickers))
                calls += 1
                try:
                    view = strategy.estimate_return(ticker, day, views[day])
                except Exception as exc:
                    errors += 1
                    first_error = first_error or f"{ticker} on {day}: {exc}"
                    if not is_ticker_failure(exc):
                        stopped = f"{ticker} on {day}: {exc}"
                        break  # every later call would fail, and wait, the same way
                    continue
                if view is not None:
                    decisions += 1
            if stopped is not None:
                break
        results.append(
            StrategyReplay(
                sid,
                len(days),
                calls,
                decisions,
                errors,
                first_error=first_error,
                stopped=stopped,
            )
        )
    report = ReplayReport(
        sessions=tuple(days),
        strategies=tuple(results),
        universe_size=len(tickers),
    )
    blockers = report.blockers()
    passed = not blockers
    detail = (
        f"{_count(len(results), 'strategy', 'strategies')} replayed without a problem over"
        f" {_count(len(days), 'session', 'sessions')}"
        if passed
        else "; ".join(blockers)
    )
    _log.info("live.replay", passed=passed, sessions=len(days), blockers=blockers)
    return ReplayReport(
        sessions=report.sessions,
        strategies=report.strategies,
        passed=passed,
        detail=detail,
        universe_size=len(tickers),
    )


def _timed_out(
    days: Sequence[date], results: Sequence[StrategyReplay], universe_size: int
) -> ReplayReport:
    _log.warning("live.replay_timed_out", sessions=len(days), strategies=len(results))
    return ReplayReport(
        sessions=tuple(days),
        strategies=tuple(results),
        passed=False,
        detail=REPLAY_TIMEOUT,
        universe_size=universe_size,
        timed_out=True,
    )


def replay_check(
    lake: Any,
    registry: Any,
    strategy_ids: Sequence[str],
    universe: Sequence[str],
    as_of: date,
    settings: ReplaySettings,
    *,
    listed: Sequence[str] | None = None,
) -> ReplayReport:
    """The replay for ``strategy_ids`` loaded from ``registry``."""
    if not settings.enabled:
        return ReplayReport(passed=None, detail="the replay is switched off")
    loaders: dict[str, Callable[[], Any]] = {
        sid: (lambda sid=sid: registry.load(sid)) for sid in dict.fromkeys(strategy_ids)
    }
    return replay_strategies(
        lake,
        loaders,
        universe,
        as_of,
        sessions=settings.sessions,
        time_limit=settings.time_limit_seconds,
        listed=listed,
    )
