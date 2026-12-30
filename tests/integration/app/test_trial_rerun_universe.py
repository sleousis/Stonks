"""What a rerun may trade and read (REQ-LEAD-GAP-9, P14, P49): the names of
the universe as it was on each day, so a name that joins later never reads
as revised data, and never the whole lake."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pandas as pd
import pytest

from stonks.app.reruns import _test_runner, rerun_on_trial
from stonks.backtest.costs import CostModelSettings
from stonks.core.clock import FixedClock
from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.production.live.record import lake_backtest_runner
from stonks.production.trial_rerun import latest_rerun
from stonks.production.universe import EmptyUniverseError
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from stonks.strategies.rule_based import RuleStrategy

SINCE = date(2026, 3, 2)


def _join(settings, ticker: str, start: date) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_universe_membership(
            pd.DataFrame([{"universe_id": "mine", "ticker": ticker, "start_date": start}])
        )


def _rerun(settings, state, through: date):
    return rerun_on_trial(
        settings,
        state,
        through,
        now=datetime(through.year, through.month, through.day, 9, tzinfo=UTC),
        open_lake=lambda: DuckDBLake(settings.lake.path),
    )


def test_a_name_that_joins_later_moves_no_past_day(settings, seeded):
    settings.production.universe = "mine"
    _join(settings, "FLAT.US", date(2026, 1, 1))
    with SqliteState(settings.state.path) as state:
        StrategyRegistry(
            state=state,
            artifacts_dir=settings.registry.artifacts_dir,
            clock=FixedClock(datetime(2026, 3, 2, 9, tzinfo=UTC)).now,
        ).register(BuyAndHold({"ticker": "UP.US", "allocation": 1.0}), [], strategy_id="up")
        first = _rerun(settings, state, date(2026, 3, 13))
        assert (first.ran, first.failed) == (1, [])
        before = latest_rerun(state, "up")
        assert before is not None and {v for _, v in before.points} == {1.0}

        _join(settings, "UP.US", date(2026, 3, 16))
        again = _rerun(settings, state, date(2026, 3, 27))
        after = latest_rerun(state, "up")
    assert again.moved == {}
    assert after is not None and after.moves == ()
    grown = dict(after.points)
    assert grown[date(2026, 3, 13)] == 1.0  # no member yet
    assert after.points[-1][1] > 1.0  # it trades once it is one


def test_a_change_of_what_a_test_trades_is_never_named_as_revised_data(settings, seeded):
    settings.production.universe = ["FLAT.US"]
    with SqliteState(settings.state.path) as state:
        StrategyRegistry(
            state=state,
            artifacts_dir=settings.registry.artifacts_dir,
            clock=FixedClock(datetime(2026, 3, 2, 9, tzinfo=UTC)).now,
        ).register(BuyAndHold({"ticker": "UP.US", "allocation": 1.0}), [], strategy_id="up")
        assert _rerun(settings, state, date(2026, 3, 13)).ran == 1

        settings.production.universe = ["FLAT.US", "UP.US"]
        assert _rerun(settings, state, date(2026, 3, 20)).moved == {}
        grown = latest_rerun(state, "up")
        assert grown is not None and grown.points[-1][1] > 1.0

        settings.production.slippage_bps = 50.0  # and the costs of a test
        dearer = _rerun(settings, state, date(2026, 3, 27))
        after = latest_rerun(state, "up")
    assert (dearer.ran, dearer.moved) == (1, {})
    assert after is not None and after.moves == ()


class Lister(BuyAndHold):
    """Asks for the names it may rank, as a strategy without a list does."""

    seen: list[list[str]] = []

    def data_tickers(self) -> tuple[str, ...]:
        return ("DOWN.US",)

    def estimate_return(self, ticker: str, as_of: date, lake: Any) -> float | None:
        self.seen.append(list(lake.bar_tickers(Interval.DAY_1)))
        return super().estimate_return(ticker, as_of, lake)


def test_a_rerun_never_ranks_the_whole_lake(settings, seeded):
    Lister.seen.clear()
    with DuckDBLake(settings.lake.path) as lake:
        found = lake_backtest_runner(lake, ["UP.US"])(
            [Lister({"ticker": "UP.US", "allocation": 1.0})],
            [1.0],
            Portfolio(cash=1000.0, positions={}),
            SINCE,
            date(2026, 3, 6),
            None,
        )
    assert len(found[0]) == 5
    assert Lister.seen
    assert {t for names in Lister.seen for t in names} == {"UP.US", "DOWN.US"}


def test_a_rerun_pays_the_market_taxes_a_test_pays(settings, seeded):
    """REQ-LAB-DATA-21: else the tax would read as a gap to the test book."""
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "UPDATE instruments SET isin = 'FR0000121014', security_type = 'common_stock'"
            " WHERE id = 'UP.US'"
        )

        def end(enabled: bool) -> float:
            settings.backtest.costs = CostModelSettings.model_validate(
                {"market_taxes": {"enabled": enabled}}
            )
            run = _test_runner(settings, lake, universe=["UP.US"])(
                [BuyAndHold({"ticker": "UP.US", "allocation": 0.5})],
                [1.0],
                Portfolio(cash=100_000.0, positions={}),
                SINCE,
                date(2026, 3, 6),
                None,
            )
            assert run.fills
            return float(run.curve[-1])

        assert end(False) - end(True) == pytest.approx(50_000 * 0.004, rel=0.05)


def _rule(**universe: Any) -> RuleStrategy:
    return RuleStrategy(
        {
            "spec": {
                "version": 1,
                "indicators": [{"id": "close", "kind": "close"}],
                "entry": {
                    "type": "compare",
                    "left": {"type": "indicator", "id": "close"},
                    "op": ">",
                    "right": {"type": "constant", "value": 0},
                },
                "rank": {"by": "close"},
                "sizing": {"max_positions": 10},
                "universe": {"asset_classes": ["equity"], **universe},
            }
        }
    )


def test_a_rerun_trades_the_stored_universe_the_strategy_chooses_from(settings, seeded):
    """REQ-FLOW-BLOCK-20: as its test and the trading run do, also when the
    daily list is another one or there is none."""
    _join(settings, "UP.US", date(2026, 1, 1))
    with DuckDBLake(settings.lake.path) as lake:

        def bought(strategies: list[Any], universe: Any) -> set[str]:
            run = _test_runner(settings, lake, universe=universe)(
                strategies,
                [1.0 / len(strategies)] * len(strategies),
                Portfolio(cash=100_000.0, positions={}),
                SINCE,
                date(2026, 3, 13),
                None,
            )
            return {f.ticker for f in run.fills}

        own, daily = _rule(universe_id="mine"), _rule()
        assert bought([own], ["FLAT.US"]) == {"UP.US"}
        assert bought([own], ()) == {"UP.US"}
        assert bought([daily], ["FLAT.US"]) == {"FLAT.US"}
        with pytest.raises(EmptyUniverseError):  # and holds nobody else back
            bought([daily], None)
        hold = BuyAndHold({"ticker": "FLAT.US", "allocation": 1.0})
        assert bought([own, hold], ["FLAT.US"]) == {"UP.US", "FLAT.US"}


def test_a_strategy_on_trial_with_its_own_list_needs_no_daily_list(settings, seeded):
    settings.production.universe = []
    _join(settings, "UP.US", date(2026, 1, 1))
    with SqliteState(settings.state.path) as state:
        StrategyRegistry(
            state=state,
            artifacts_dir=settings.registry.artifacts_dir,
            clock=FixedClock(datetime(2026, 3, 2, 9, tzinfo=UTC)).now,
        ).register(_rule(universe_id="mine"), [], strategy_id="own")
        found = _rerun(settings, state, date(2026, 3, 13))
        grown = latest_rerun(state, "own")
    assert (found.ran, found.failed, found.reason) == (1, [], None)
    assert grown is not None and grown.points[-1][1] > 1.0


def test_the_buy_check_asks_about_the_strategys_own_list(settings, seeded):
    """REQ-LEAD-COST-5: never about the daily list the strategy cannot choose from."""
    from stonks.app.buyable import BuyableService
    from stonks.app.context import AppContext

    settings.production.universe = ["FLAT.US"]
    _join(settings, "UP.US", date(2026, 1, 1))
    context = AppContext(settings)
    with context.state() as state:
        registry = context.registry_on(state)
        registry.register(_rule(universe_id="mine"), [], strategy_id="own")
        registry.register(_rule(), [], strategy_id="daily")
        service = BuyableService(context)
        assert service.choices(state, "own") == ["UP.US"]
        assert service.choices(state, "daily") == ["FLAT.US"]
