"""The scheduled work that reruns a test beside a real or a trial result:

- :func:`record_real_money`, after each session: the three returns of every
  real-money portfolio (REQ-LEAD-GAP-1) and the gap between them split by
  cause (REQ-LEAD-GAP-10, -11);
- :func:`rerun_on_trial`, once a week: every strategy on trial over its
  days on trial (REQ-LEAD-GAP-9).

Both read the lake, which one process holds. The scheduler calls them with
its own lake, and a scheduler outside the server asks the server
(:class:`RerunService`, ``POST /api/health/real-money-records/run`` and
``POST /api/health/trial-reruns/run``). Neither trades, and neither counts
a look at the data.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from contextlib import AbstractContextManager
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from stonks.app.context import AppContext
from stonks.backtest.tax_facts import with_tax_facts
from stonks.core.clock import SYSTEM_CLOCK, FixedClock
from stonks.core.types import Portfolio as Book
from stonks.logging import get_logger
from stonks.production.live.gap_sessions import split_gaps
from stonks.production.live.record import (
    BacktestReplay,
    BacktestRunner,
    ReplayRun,
    lake_backtest_runner,
    real_money_portfolios,
    record_days,
)
from stonks.production.own_lists import own_universe
from stonks.production.trial_rerun import rerun_trials, reruns_due
from stonks.production.universe import EmptyUniverseError, production_tickers, window_tickers
from stonks.registry.store import StrategyRegistry
from stonks.registry.versions import ModelVersionRegistry
from stonks.store.state import SqliteState
from stonks.strategies.rules.meaning import rule_inside

_log = get_logger("stonks.app.reruns")

OpenLake = Callable[[], AbstractContextManager[Any]]


class RerunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The last session to cover (default: today).
    as_of: date | None = None


class RealMoneyRecordsView(BaseModel):
    #: Portfolios whose session was stored.
    recorded: int


class TrialRerunsView(BaseModel):
    #: Strategies on trial that ran.
    ran: int
    #: Strategies whose rerun failed, the server log says why.
    failed: list[str]
    #: Per strategy, how many past days revised data moved.
    moved: dict[str, int]
    #: Why nothing ran, when nothing did.
    reason: str | None = None


def _registry(settings: Any, state: SqliteState) -> StrategyRegistry:
    return StrategyRegistry(state=state, artifacts_dir=Path(settings.registry.artifacts_dir))


def _setup_id(settings: Any) -> str:
    """What a rerun trades and pays besides the strategy itself: the
    configured universe, the costs and the construction of a test. A change
    of one starts a new comparison, so it is never named as revised data."""
    production = settings.production
    parts = [
        production.universe,
        production.slippage_bps,
        production.fee_per_trade,
        production.initial_cash,
        settings.backtest.model_dump(mode="json"),
    ]
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _has_universe(settings: Any, lake: Any, day: date) -> bool:
    try:
        production_tickers(lake, settings.production.universe, day)
    except EmptyUniverseError:
        return False
    return True


def _own_list(strategy: Any) -> str | None:
    """The stored universe a loaded strategy chooses from itself, or
    ``None`` for the list of the daily trading run (REQ-FLOW-BLOCK-20)."""
    inside = rule_inside(strategy)
    named = inside.spec["universe"].get("universe_id") if inside is not None else None
    return named if isinstance(named, str) and named else None


def _test_runner(settings: Any, lake: Any, *, universe: Any) -> BacktestRunner:
    """Reruns over the names the strategies of a run choose from: the stored
    universe of their own, as in their test, else ``universe``, the list of
    the daily trading run. A book whose strategies choose from different
    lists trades the names of all of them, and a rule strategy reads only
    its own list among these. ``universe`` is ``None`` when there is no daily
    list, and a strategy that needs it then does not run."""

    def run(
        strategies: Sequence[Any],
        weights: Sequence[float],
        book: Book,
        first_day: date,
        day: date,
        currency: str | None,
    ) -> ReplayRun | tuple[Sequence[date], Sequence[float]] | str:
        own = {_own_list(s) for s in strategies}
        named = sorted(u for u in own if u is not None)
        if universe is None and None in own:
            raise EmptyUniverseError("the list of the daily trading run is empty")
        if not named:
            names: Any = universe
        elif len(own) == 1:
            names = named[0]
        else:
            lists = [*([universe] if None in own and universe else []), *named]
            found = (t for u in lists for t in window_tickers(lake, u, first_day, day))
            names = list(dict.fromkeys(found))
        runner = _runner_over(settings, lake, universe=names)
        return runner(strategies, weights, book, first_day, day, currency)

    return run


def _runner_over(settings: Any, lake: Any, *, universe: Any) -> BacktestRunner:
    """A backtest with the costs, fills and construction a test has, so a
    difference from a real or a trial result is never one of those.

    With a stored universe (its id) each name trades only on the days it was
    a member (P14). A name that joins later would else trade in the past as
    well, and its days would read as moved by revised data."""
    from stonks.execution.brokers.simulated import SimulatedCosts

    costs = SimulatedCosts.from_settings(settings)
    fills = settings.backtest.execution.fill_model
    stored = universe if isinstance(universe, str) else None

    def broker(book: Book, names: Sequence[str], first_day: date, day: date) -> Any:
        # with the market taxes a test of these days charges (REQ-LAB-DATA-21)
        if costs.model is None:
            return costs.build_broker(book, fills())
        taxed = with_tax_facts(costs.model, lake, names, start=first_day, end=day)
        return replace(costs, model=taxed).build_broker(book, fills())

    def members(first_day: date, day: date) -> list[str]:
        return window_tickers(lake, universe, first_day, day)

    return lake_backtest_runner(
        lake,
        members if universe else (),
        make_broker=broker,
        options={
            "universe_id": stored,
            "construction": settings.backtest.construction,
            "lots": settings.backtest.lots,
            "delisting": settings.backtest.delisting,
        },
    )


def record_real_money(
    settings: Any, state: SqliteState, day: date, *, now: datetime, open_lake: OpenLake
) -> int:
    """Store the session of every real-money portfolio's record and split
    its gap by cause. Returns how many were stored. The lake stays closed
    while no portfolio trades real money."""
    if not real_money_portfolios(state):
        return 0
    registry = _registry(settings, state)
    versions = ModelVersionRegistry.on(registry)

    def load(s: Any) -> Any:
        if s.version is not None:
            return versions.load(s.strategy_id, s.version)
        return registry.load(s.strategy_id)

    clock = FixedClock(now)
    with open_lake() as lake:
        # without a universe the replay still trades what the book holds
        universe = settings.production.universe if _has_universe(settings, lake, day) else ()
        replay = BacktestReplay(load, _test_runner(settings, lake, universe=universe))
        stored = record_days(state, day, replay=replay, clock=clock)
        split_gaps(
            state,
            lake,
            replay,
            [r.portfolio_id for r in stored if r.replay_return is not None],
            day,
            alert=settings.production.live.return_gap_alert,
            clock=clock,
        )
        return len(stored)


def rerun_on_trial(
    settings: Any, state: SqliteState, through: date, *, now: datetime, open_lake: OpenLake
) -> TrialRerunsView:
    """Rerun each strategy on trial, and each approved one followed on
    paper, over its days since it went on trial."""
    from stonks.lab.manifest import source_hash

    registry = _registry(settings, state)
    on_trial = reruns_due(state, registry)
    if not on_trial:
        return TrialRerunsView(ran=0, failed=[], moved={}, reason="nothing_on_trial")
    versions = ModelVersionRegistry.on(registry)

    def model_version(strategy_id: str) -> int | None:
        try:
            return versions.live(strategy_id).version
        except (StopIteration, KeyError):
            return None  # a strategy that fits no model

    with open_lake() as lake:
        universe = settings.production.universe
        if not _has_universe(settings, lake, through):
            # a strategy with a list of its own needs no list of the daily run
            if not any(own_universe(h.class_path, h.params) for h in on_trial):
                return TrialRerunsView(ran=0, failed=[], moved={}, reason="empty_universe")
            universe = None
        found = rerun_trials(
            state,
            registry,
            _test_runner(settings, lake, universe=universe),
            through=through,
            initial_cash=settings.production.initial_cash,
            code=f"{source_hash()}:{_setup_id(settings)}",
            model_version=model_version,
            clock=FixedClock(now),
        )
    return TrialRerunsView(ran=len(found.ran), failed=found.failed, moved=found.moved)


class RerunService:
    """Both runs inside the server, through its own stores. A run takes
    minutes and its caller may ask again meanwhile, so whoever asks for the
    same day while it runs gets that run's result and starts none."""

    def __init__(self, context: AppContext) -> None:
        self._ctx = context
        self._lock = threading.Lock()
        self._running: dict[tuple[str, date], Future[Any]] = {}

    def record_real_money(self, as_of: date | None = None) -> RealMoneyRecordsView:
        now = SYSTEM_CLOCK.now()
        day = as_of or now.date()

        def work() -> RealMoneyRecordsView:
            with self._ctx.state() as state:
                recorded = record_real_money(
                    self._ctx.settings, state, day, now=now, open_lake=self._ctx.lake
                )
            return RealMoneyRecordsView(recorded=recorded)

        return self._once("real_money", day, work)

    def trial_reruns(self, as_of: date | None = None) -> TrialRerunsView:
        now = SYSTEM_CLOCK.now()
        day = as_of or now.date()

        def work() -> TrialRerunsView:
            with self._ctx.state() as state:
                return rerun_on_trial(
                    self._ctx.settings, state, day, now=now, open_lake=self._ctx.lake
                )

        return self._once("trial", day, work)

    def _once[T](self, kind: str, day: date, work: Callable[[], T]) -> T:
        key = (kind, day)
        mine: Future[T] = Future()
        with self._lock:
            running = self._running.setdefault(key, mine)
        if running is not mine:
            return running.result()
        try:
            result = work()
        except BaseException as exc:
            mine.set_exception(exc)
            raise
        else:
            mine.set_result(result)
            return result
        finally:
            with self._lock:
                del self._running[key]
