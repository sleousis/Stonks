"""A strategy that chooses from a stored universe is scored over its members
on the day, and over nothing else (REQ-FLOW-BLOCK-19, -20, FLOW20)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.backtest.costs import CostModelSettings
from stonks.backtest.market_taxes import MarketTaxSettings
from stonks.backtest.tax_facts import with_tax_facts
from stonks.core.protocols import SurvivalReport
from stonks.production.own_lists import own_lists, own_universe_ids
from stonks.production.ranker import Ranker
from stonks.production.tick import TickSettings, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.rule_based import RuleStrategy
from stonks.universes.usage import strategy_universes
from tests.fixtures.governance import seed_status

DAY = date(2026, 3, 20)


def _spec(**universe) -> dict:
    return {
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


@pytest.fixture
def env(tmp_path, lake_trending):
    lake = lake_trending
    span = {"universe_id": "LIST", "start_date": date(2020, 1, 1)}
    lake.upsert_universe_membership(
        pd.DataFrame(
            [
                {**span, "ticker": "DOWN.US", "end_date": None},
                {**span, "ticker": "FLAT.US", "end_date": date(2026, 3, 1)},
            ]
        )
    )
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    yield lake, state, registry
    state.close()


def _register(registry, status="active", **universe) -> str:
    sid = registry.register(
        RuleStrategy({"spec": _spec(**universe)}),
        reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
    )
    seed_status(registry, sid, status)
    return sid


def test_each_strategy_scores_its_own_list(env, tmp_path):
    lake, state, registry = env
    artifacts = tmp_path / "artifacts"
    mine = _register(registry, universe_id="LIST")
    daily = _register(registry)
    assert own_universe_ids(state) == ["LIST"]
    lists = own_lists(registry, lake, DAY)
    assert {k: v.names for k, v in lists.items()} == {mine: ("DOWN.US",)}  # FLAT.US left
    picks = Ranker(registry=registry, lake=lake, universe=["UP.US"], own=lists).rank(DAY)
    assert {(sid, ticker) for _, sid, ticker in picks} == {(mine, "DOWN.US"), (daily, "UP.US")}
    assert strategy_universes(state, artifacts)[mine] == ("active", "LIST")


def test_a_leaver_was_still_a_member_before_it_left(env):
    lake, _, registry = env
    mine = _register(registry, universe_id="LIST")
    before = own_lists(registry, lake, date(2026, 2, 20))[mine]
    assert before.names == ("DOWN.US", "FLAT.US")


def test_the_daily_run_buys_from_the_strategys_list(env):
    lake, state, registry = env
    sid = _register(registry, universe_id="LIST")
    settings = TickSettings(universe=["UP.US"], initial_cash=10_000.0)
    run_tick(state, lake, registry, settings, as_of=DAY)
    bought = state.sql("SELECT ticker, strategy_id FROM orders WHERE side = 'buy'")
    assert {(r["ticker"], r["strategy_id"]) for r in bought} == {("DOWN.US", sid)}


def test_a_run_over_a_few_names_scores_only_those_of_the_list(env):
    lake, state, registry = env
    _register(registry, universe_id="LIST")
    settings = TickSettings(universe=["UP.US"], initial_cash=10_000.0, scoped=True)
    run_tick(state, lake, registry, settings, as_of=DAY)
    assert state.sql("SELECT COUNT(*) FROM orders")[0][0] == 0


def test_an_empty_list_is_not_scored_and_sells_nothing(env):
    lake, state, registry = env
    sid = _register(registry, universe_id="LIST")
    settings = TickSettings(universe=["UP.US"], initial_cash=10_000.0)
    run_tick(state, lake, registry, settings, as_of=DAY)
    lake.con.execute("DELETE FROM universe_membership")
    lists = own_lists(registry, lake, DAY)
    assert lists[sid].names == ()
    result = run_tick(state, lake, registry, settings, as_of=date(2026, 3, 23))
    assert result is not None
    assert state.sql("SELECT COUNT(*) FROM orders WHERE side = 'sell'")[0][0] == 0


def test_a_strategy_on_trial_uses_its_list_too(env):
    lake, state, registry = env
    sid = _register(registry, status="shadow", universe_id="LIST")
    settings = TickSettings(universe=["UP.US"], initial_cash=10_000.0)
    run_tick(state, lake, registry, settings, as_of=DAY)
    rows = state.sql("SELECT DISTINCT ticker FROM shadow_decisions WHERE strategy_id = ?", [sid])
    assert {r["ticker"] for r in rows} == {"DOWN.US"}


def test_a_scheduled_run_loads_the_bars_of_the_lists(env, tmp_path):
    """The daily ingest covers them, a list that cannot be read stops nothing,
    and a job over its own names adds none."""
    from types import SimpleNamespace

    from stonks.scheduling.jobs import own_list_names

    _, _, registry = env
    _register(registry, universe_id="LIST")
    _register(registry, status="shadow", universe_id="GONE")
    _register(registry, status="retired", universe_id="OLD")

    def members(universe_id: str, day: date) -> list[str]:
        assert day == DAY
        return {"LIST": ["DOWN.US"], "OLD": ["OLD.US"]}[universe_id]

    def ctx(**params) -> SimpleNamespace:
        settings = SimpleNamespace(state=SimpleNamespace(path=str(tmp_path / "state.sqlite")))
        return SimpleNamespace(settings=settings, params=params, fire=SimpleNamespace(as_of=DAY))

    assert own_list_names(ctx(), members) == ["DOWN.US"]
    assert own_list_names(ctx(tickers=["X.US"]), members) == []


def _bar(ticker: str, day: date) -> dict:
    return {
        "ticker": ticker,
        "date": day,
        "open": 50.0,
        "high": 50.0,
        "low": 50.0,
        "close": 50.0,
        "adj_close": 50.0,
        "volume": 1_000_000,
    }


@pytest.mark.parametrize("list_trades", [False, True])
def test_prices_that_stopped_are_judged_on_the_strategys_own_list(env, list_trades):
    """An update that failed for one list says nothing about the other names,
    and the other way round: only who reads those prices is not scored."""
    lake, _, registry = env
    span = {"universe_id": "TWO", "start_date": date(2020, 1, 1), "end_date": None}
    listed = ("FLAT.US", "DOWN.US")
    shared = ("UP.US", "SIDE.US")
    lake.upsert_universe_membership(pd.DataFrame([{**span, "ticker": t} for t in listed]))
    lake.con.execute("INSERT INTO instruments (id, asset_class) VALUES ('SIDE.US', 'equity')")
    lake.upsert_prices(pd.DataFrame([_bar("SIDE.US", date(2026, 3, 31))]))
    day = date(2026, 4, 20)  # weeks after the last bar of every name
    lake.upsert_prices(pd.DataFrame([_bar("FLAT.US" if list_trades else "UP.US", day)]))
    mine = _register(registry, universe_id="TWO")
    daily = _register(registry)

    ranker = Ranker(
        registry=registry,
        lake=lake,
        universe=list(shared),
        own=own_lists(registry, lake, day),
    )
    signals = ranker.score(day)

    held, scored = (daily, mine) if list_trades else (mine, daily)
    assert set(signals.unscored) == {held}
    assert "no daily price of any name" in signals.unscored[held].error
    assert signals.scores[scored] and held not in signals.scores


def test_the_names_of_a_list_pay_their_market_tax(env):
    """The tax facts are read for what a strategy's own list adds as well."""
    lake, state, registry = env
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, isin, security_type, currency)"
        " VALUES ('MC.PA', 'equity', 'FR0000121014', 'common_stock', 'EUR')"
    )
    days = [d.date() for d in pd.bdate_range("2026-01-05", "2026-03-24")]
    lake.upsert_prices(pd.DataFrame([_bar("MC.PA", d) for d in days]))
    span = {"universe_id": "PARIS", "start_date": date(2020, 1, 1), "end_date": None}
    lake.upsert_universe_membership(pd.DataFrame([{**span, "ticker": "MC.PA"}]))
    _register(registry, universe_id="PARIS")

    costs = CostModelSettings(market_taxes=MarketTaxSettings(enabled=True))
    settings = TickSettings(universe=["UP.US"], initial_cash=10_000.0, costs=costs)
    for day in (DAY, date(2026, 3, 23)):
        run_tick(state, lake, registry, settings, as_of=day)
    (fill,) = state.sql("SELECT quantity, price, fee FROM fills WHERE ticker = 'MC.PA'")
    free = costs.model_copy(update={"market_taxes": MarketTaxSettings()})
    taxed = with_tax_facts(costs, lake, ["MC.PA"], end=DAY).market_taxes
    rate = taxed.bps("MC.PA", "buy", date(2026, 3, 23)) / 10_000
    assert rate > 0
    untaxed = free.for_asset_class("equity").fee_bps / 10_000
    paid = fill["quantity"] * fill["price"]
    assert fill["fee"] == pytest.approx(paid * (rate + untaxed), rel=0.01)
