"""The European starter set (REQ-LEAD-START-4): a new install can choose
funds an EU retail client may buy, and every starter strategy run over
them places no order the key information document rule drops."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.accounts.rules import AccountProfile, AccountRuleInputs, InstrumentFacts
from stonks.accounts.rules.buyable import unbuyable
from stonks.accounts.rules.eu_uk import EEA
from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Portfolio
from stonks.lab.catalog import load_strategy_class
from stonks.registry.store import StrategyRegistry
from stonks.starter import (
    STARTER_ISINS_EU,
    STARTER_SETS,
    STARTER_UNIVERSE,
    STARTER_UNIVERSE_EU,
    install_starters,
    starter_info,
)
from stonks.store.state import SqliteState
from tests.unit.trend_helpers import build_lake

DATES = pd.bdate_range("2024-01-01", periods=320)
EU_RETAIL = AccountProfile(portfolio_id="pf", jurisdiction="eu", base_currency="EUR")
FACTS = {
    t: InstrumentFacts(security_type="etf", isin=isin, currency="EUR")
    for t, isin in STARTER_ISINS_EU.items()
}
INPUTS = AccountRuleInputs(profile=EU_RETAIL, as_of=date(2026, 12, 18), instruments=FACTS)


def test_every_european_fund_is_domiciled_in_the_eea():
    assert len(STARTER_UNIVERSE_EU) == len(STARTER_UNIVERSE) == 10
    assert all(isin[:2] in EEA for isin in STARTER_ISINS_EU.values())
    assert all(len(isin) == 12 for isin in STARTER_ISINS_EU.values())


def test_an_eu_retail_account_may_buy_every_one_and_none_of_the_us_set():
    assert unbuyable(INPUTS, STARTER_UNIVERSE_EU) == []
    us_facts = {
        t: InstrumentFacts(security_type="etf", isin="US0000000000") for t in STARTER_UNIVERSE
    }
    us = AccountRuleInputs(profile=EU_RETAIL, as_of=date(2026, 12, 18), instruments=us_facts)
    assert len(unbuyable(us, STARTER_UNIVERSE)) == len(STARTER_UNIVERSE)


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    rng = np.random.default_rng(11)
    series = {
        t: 100.0 * np.cumprod(1.0 + rng.normal(0.0006 * (i % 4 - 1), 0.01, len(DATES)))
        for i, t in enumerate(STARTER_UNIVERSE_EU)
    }
    db = build_lake(tmp_path_factory.mktemp("starter_eu") / "lake.duckdb", series, dates=DATES)
    yield db
    db.close()


@pytest.mark.parametrize("spec", STARTER_SETS["eu"].starters, ids=lambda s: s.id)
def test_each_starter_over_the_european_set_has_no_order_dropped(spec, lake):
    strategy = load_strategy_class(spec.class_path)(dict(spec.params))  # type: ignore[call-arg]
    broker = SimulatedBroker(Portfolio(cash=100_000.0))
    config = BacktestConfig(
        start=DATES[0].date(), end=DATES[-1].date(), universe=list(STARTER_UNIVERSE_EU)
    )
    Backtester([strategy], broker, lake, config).run()
    bought = {f.ticker for f in broker.fills if f.side == "buy"}
    assert bought, f"{spec.id} bought nothing over the European set"
    assert bought <= set(STARTER_UNIVERSE_EU)
    assert unbuyable(INPUTS, bought) == []


def test_a_new_install_can_choose_the_european_set(tmp_path):
    from stonks.config_overrides import OverrideStore

    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    try:
        registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
        done = install_starters(
            state, registry, actor="service:cli", current_universe=[], starter_set="eu"
        )
        assert done.universe == STARTER_UNIVERSE_EU
        assert "starter_buy_and_hold_eu" in done.registered
        assert "starter_buy_and_hold" not in done.registered
        assert OverrideStore(state).values()["production.universe"] == list(STARTER_UNIVERSE_EU)
        held = registry.load("starter_buy_and_hold_eu")
        assert held.params["ticker"] == "SXR8.XETRA"
        assert starter_info("starter_buy_and_hold_eu") is not None
        assert all(h.status == "shadow" for h in registry.list_all())
    finally:
        state.close()
