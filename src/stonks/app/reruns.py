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

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from stonks.app.context import AppContext
from stonks.core.clock import FixedClock
from stonks.logging import get_logger
from stonks.production.live.gap_sessions import lake_cash_rate, split_gaps
from stonks.production.live.record import (
    BacktestReplay,
    BacktestRunner,
    lake_backtest_runner,
    real_money_portfolios,
    record_days,
)
from stonks.production.trial_rerun import rerun_trials
from stonks.production.universe import EmptyUniverseError, production_tickers
from stonks.registry.store import StrategyRegistry
from stonks.registry.versions import ModelVersionRegistry
from stonks.store.state import SqliteState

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


def _test_runner(settings: Any, lake: Any, universe: list[str]) -> BacktestRunner:
    """A backtest with the costs, fills and construction a test has, so a
    difference from a real or a trial result is never one of those."""
    from stonks.execution.brokers.simulated import SimulatedCosts

    costs = SimulatedCosts.from_settings(settings)
    fills = settings.backtest.execution.fill_model
    return lake_backtest_runner(
        lake,
        universe,
        make_broker=lambda book: costs.build_broker(book, fills()),
        options={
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
        try:
            universe = production_tickers(lake, settings.production.universe, day)
        except EmptyUniverseError:
            universe = []
        replay = BacktestReplay(
            load, _test_runner(settings, lake, universe), cash_rate=lake_cash_rate(lake)
        )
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
    """Rerun each strategy on trial over its days on trial."""
    from stonks.lab.manifest import source_hash

    registry = _registry(settings, state)
    if not registry.list_all(status="shadow"):
        return TrialRerunsView(ran=0, failed=[], moved={}, reason="nothing_on_trial")
    versions = ModelVersionRegistry.on(registry)

    def model_version(strategy_id: str) -> int | None:
        try:
            return versions.live(strategy_id).version
        except (StopIteration, KeyError):
            return None  # a strategy that fits no model

    with open_lake() as lake:
        try:
            universe = production_tickers(lake, settings.production.universe, through)
        except EmptyUniverseError:
            return TrialRerunsView(ran=0, failed=[], moved={}, reason="empty_universe")
        found = rerun_trials(
            state,
            registry,
            _test_runner(settings, lake, universe),
            through=through,
            initial_cash=settings.production.initial_cash,
            code=source_hash(),
            model_version=model_version,
            clock=FixedClock(now),
        )
    return TrialRerunsView(ran=len(found.ran), failed=found.failed, moved=found.moved)


class RerunService:
    """Both runs inside the server, through its own stores."""

    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def record_real_money(self, as_of: date | None = None) -> RealMoneyRecordsView:
        now = datetime.now(UTC)
        with self._ctx.state() as state:
            recorded = record_real_money(
                self._ctx.settings, state, as_of or now.date(), now=now, open_lake=self._ctx.lake
            )
        return RealMoneyRecordsView(recorded=recorded)

    def trial_reruns(self, as_of: date | None = None) -> TrialRerunsView:
        now = datetime.now(UTC)
        with self._ctx.state() as state:
            return rerun_on_trial(
                self._ctx.settings, state, as_of or now.date(), now=now, open_lake=self._ctx.lake
            )
