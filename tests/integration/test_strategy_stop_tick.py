"""A strategy its owner stopped in a portfolio opens nothing there in the
trading run, and every other strategy trades on (owner decision PORT5,
REQ-PORT-HALT-23)."""

from __future__ import annotations

from datetime import date

from stonks.production.strategy_stops import stop_strategy
from stonks.store.state import SqliteState


def _tick_with_stop(tmp_path, lake, stopped: str):
    from stonks.core.protocols import SurvivalReport
    from stonks.production.tick import TickSettings, run_tick
    from stonks.registry.store import StrategyRegistry
    from stonks.strategies.examples.buy_and_hold import BuyAndHold
    from tests.fixtures.governance import seed_status

    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    registry = StrategyRegistry(state=s, artifacts_dir=tmp_path / "artifacts")
    registry.register(
        BuyAndHold({"ticker": "UP.US", "allocation": 0.4}),
        reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
        strategy_id="bh_up",
    )
    seed_status(registry, "bh_up", "active")
    stop_strategy(
        s,
        portfolio_id="pf_default",
        strategy_id=stopped,
        user_id="usr_owner",
        actor="user:usr_owner",
        reason="odd fills",
    )
    settings = TickSettings(universe=["UP.US"], initial_cash=10_000.0)
    return s, run_tick(s, lake, registry, settings, as_of=date(2026, 3, 20))


def test_a_stopped_strategy_buys_nothing_in_that_portfolio(tmp_path, lake_trending):
    s, result = _tick_with_stop(tmp_path, lake_trending, "bh_up")
    try:
        assert result.orders_placed == 0 and s.count_rows("orders") == 0
    finally:
        s.close()


def test_another_strategys_stop_leaves_the_book_trading(tmp_path, lake_trending):
    s, result = _tick_with_stop(tmp_path, lake_trending, "someone_else")
    try:
        assert result.orders_placed == 1
    finally:
        s.close()
