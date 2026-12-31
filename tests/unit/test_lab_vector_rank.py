"""Vectorised books with the engine's costs, and rank tests (REQ-LEAD-RANK-7).

The core check runs the same target weights through the event
``Backtester`` (a strategy that trades to the weights) and through
``simulate_portfolio``, with the same cost model, and asks for the same
equity curve bar by bar."""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.backtest.costs import (
    AssetClassCostModel,
    CostModelSettings,
    ExecAlgoAssumption,
    FixedCostModel,
)
from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.market_taxes import MarketTaxSettings, TaxFacts
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Order, Portfolio
from stonks.lab.rank_test import RankTestOptions, bucket_targets, rank_test
from stonks.lab.vectorized import (
    ORDER_DUST,
    MarketPanel,
    decision_rows,
    grid_backtest,
    market_panel,
    price_trades,
    simulate_portfolio,
)
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples.momentum import Momentum

DAYS = pd.bdate_range("2024-01-02", periods=90)
TICKERS = [f"T{i:02d}.US" for i in range(12)]
EVERY = 5


def _bars(seed: int = 11) -> dict[str, pd.DataFrame]:
    """Opens that gap from the previous close and volumes that vary, so the
    next-open fill and the volume impact both matter."""
    rng = np.random.default_rng(seed)
    out = {}
    for i, t in enumerate(TICKERS):
        close = 20.0 * (i + 1) * np.exp(np.cumsum(rng.normal(0.0004 * (i - 5), 0.02, len(DAYS))))
        gap = np.exp(rng.normal(0.0, 0.01, len(DAYS)))
        open_ = np.concatenate([[close[0]], close[:-1]]) * gap
        out[t] = pd.DataFrame(
            {
                "ticker": t,
                "date": [d.date() for d in DAYS],
                "open": open_,
                "high": np.maximum(open_, close) * 1.01,
                "low": np.minimum(open_, close) * 0.99,
                "close": close,
                "adj_close": close,
                "volume": rng.uniform(2e3, 5e4, len(DAYS)).round(),
            }
        )
    return out


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    db = DuckDBLake(tmp_path_factory.mktemp("vector_rank") / "lake.duckdb")
    db.migrate()
    db.upsert_prices(pd.concat(_bars().values(), ignore_index=True))
    for t in TICKERS:
        cls = "crypto" if t == "T11.US" else "equity"
        db.con.execute("INSERT INTO instruments (id, asset_class) VALUES (?, ?)", [t, cls])
    yield db
    db.close()


def _scores(seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    values = rng.normal(size=(len(DAYS), len(TICKERS)))
    values[rng.random(values.shape) < 0.1] = np.nan  # some names unscored on some days
    return pd.DataFrame(values, index=DAYS, columns=TICKERS)


class _TargetBook:
    """Trades to a weight table at each decision, sells first: the engine's
    side of the comparison. Same sizing and dust rule as the fast path."""

    id = "book"

    def __init__(self, weights: pd.DataFrame) -> None:
        self._w = weights

    def estimate_return(self, ticker, as_of, lake):
        return None

    def decide(self, my_picks, portfolio, prices, as_of):
        key = pd.Timestamp(as_of).normalize()
        if key not in self._w.index:
            return []
        row = self._w.loc[key]
        equity = portfolio.total_value(prices)
        sells: list[Order] = []
        buys: list[Order] = []
        for t in self._w.columns:
            price = prices.get(t)
            if price is None or not price > 0:
                continue
            held = portfolio.positions.get(t, 0.0)
            target = float(row[t]) * equity / price
            delta = target - held
            if abs(delta) <= ORDER_DUST * max(abs(target), abs(held)):
                continue
            side = "buy" if delta > 0 else "sell"
            order = Order(f"{key:%Y%m%d}:{t}:{side}", t, side, abs(delta), strategy_id=self.id)
            (buys if delta > 0 else sells).append(order)
        return sells + buys


def _engine_curve(lake, weights: pd.DataFrame, cost_model, cash: float) -> np.ndarray:
    config = BacktestConfig(
        start=DAYS[0].date(),
        end=DAYS[-1].date(),
        universe=TICKERS,
        rebalance_every_bars=EVERY,
    )
    broker = SimulatedBroker(Portfolio(cash=cash), cost_model=cost_model)
    report = Backtester([_TargetBook(weights)], broker, lake, config).run()
    return np.asarray(report.equity_curve, dtype=float)


def _taxed_model():
    """Half the names are large French companies. A trade that lost its day
    would fall back to 2012, before the tax, and cost less than the engine's."""
    large = TaxFacts(company_country="FR", kind="common_stock", values_eur={2024: 5e9})
    rules = MarketTaxSettings(
        enabled=True, facts=dict.fromkeys(TICKERS[::2], large), on=date(2012, 1, 2)
    )
    return CostModelSettings.realistic().model_copy(update={"market_taxes": rules}).build()


COST_MODELS = {
    "market_taxes": _taxed_model,
    "zero": lambda: AssetClassCostModel(CostModelSettings()),
    "realistic": lambda: CostModelSettings.realistic().build(),
    "ibkr_commission": lambda: CostModelSettings.ibkr().build(),
    "vwap_algo": lambda: (
        CostModelSettings.realistic()
        .model_copy(update={"exec_algo": ExecAlgoAssumption(name="vwap")})
        .build()
    ),
    "fixed_fee": lambda: FixedCostModel(slippage_bps=10.0, fee_per_trade=1.0),
    "sqrt_vol_spread": lambda: (
        CostModelSettings.realistic()
        .model_copy(update={"impact_model": "sqrt_vol", "half_spread_model": "corwin_schultz"})
        .build()
    ),
}


@pytest.mark.parametrize("name", sorted(COST_MODELS))
@pytest.mark.parametrize("bucket", [0, 3])
def test_a_bucket_book_matches_the_event_engine(lake, name, bucket):
    cash = 50_000.0
    model = COST_MODELS[name]()
    panel = market_panel(lake, TICKERS, DAYS[0].date(), DAYS[-1].date(), cost_model=model)
    rows = decision_rows(panel.closes.index, EVERY)
    books, _ = bucket_targets(_scores().reindex(rows), 4, 2, gross=0.9)
    weights = books[bucket]

    fast = simulate_portfolio(panel, weights, cost_model=model, cash=cash)
    engine = _engine_curve(lake, weights, COST_MODELS[name](), cash)

    assert len(fast.equity) == len(engine)
    np.testing.assert_allclose(fast.equity, engine, rtol=1e-9)
    if name != "zero":
        assert fast.costs.sum() > 0
        assert fast.equity[-1] < simulate_portfolio(panel, weights, cash=cash).equity[-1] + 1e-6


def test_the_array_prices_equal_the_cost_model_trade_by_trade():
    rng = np.random.default_rng(7)
    n = 200
    tickers = [f"X{i}" for i in range(n)]
    qty = rng.uniform(1.0, 5e4, n)
    price = rng.uniform(1.0, 500.0, n)
    volume = rng.uniform(0.0, 1e6, n)
    volume[:5] = 0.0
    volume[5:10] = np.nan
    qty[10:30] = rng.uniform(0.001, 0.5, 20)  # small orders pay the least fee
    classes = rng.choice(["equity", "crypto", "bond", "commodity"], n).tolist()
    for model in (
        CostModelSettings.realistic().build(),
        COST_MODELS["vwap_algo"](),
    ):
        for side in ("buy", "sell"):
            kwargs = {
                "tickers": tickers,
                "side": side,
                "quantities": qty,
                "prices": price,
                "volumes": volume,
                "asset_classes": classes,
            }
            fast = price_trades(model, **kwargs)
            exact = price_trades(model, exact=True, **kwargs)
            np.testing.assert_allclose(fast[0], exact[0], rtol=1e-12)
            np.testing.assert_allclose(fast[1], exact[1], rtol=1e-12)


def test_buys_cash_cannot_pay_shrink_together_and_cash_stays_positive(lake):
    model = CostModelSettings.realistic().build()
    panel = market_panel(lake, TICKERS, DAYS[0].date(), DAYS[-1].date())
    rows = decision_rows(panel.closes.index, EVERY)
    weights = pd.DataFrame(1.0 / len(TICKERS), index=rows, columns=TICKERS)
    run = simulate_portfolio(panel, weights, cost_model=model, cash=10_000.0)
    # a full book with costs cannot be paid in full: the buys shrink, and
    # cash ends each bar at zero or above, never as a loan
    assert run.cash.min() >= -1e-6
    assert run.cash[1] < 0.01 * 10_000.0  # nearly all of it went into the first buys
    assert np.all(np.isfinite(run.equity)) and run.equity.min() > 0


def test_bad_weights_and_bars_are_refused(lake):
    panel = market_panel(lake, TICKERS, DAYS[0].date(), DAYS[-1].date())
    negative = pd.DataFrame(-0.1, index=DAYS[:1], columns=TICKERS)
    with pytest.raises(ValueError, match="long only"):
        simulate_portfolio(panel, negative)
    elsewhere = pd.DataFrame(0.1, index=[pd.Timestamp("2030-01-01")], columns=TICKERS)
    with pytest.raises(ValueError, match="bar of the panel"):
        simulate_portfolio(panel, elsewhere)
    with pytest.raises(ValueError, match="cash"):
        simulate_portfolio(panel, negative.abs(), cash=0.0)


def test_a_stats_model_needs_a_panel_built_with_it(lake):
    panel = market_panel(lake, TICKERS, DAYS[0].date(), DAYS[-1].date())
    weights = pd.DataFrame(0.05, index=DAYS[:1], columns=TICKERS)
    with pytest.raises(ValueError, match="lagged statistics"):
        simulate_portfolio(panel, weights, cost_model=COST_MODELS["sqrt_vol_spread"]())


def test_a_panel_refuses_misaligned_tables():
    closes = pd.DataFrame({"A": [1.0, 2.0]}, index=DAYS[:2])
    with pytest.raises(ValueError, match="same rows"):
        MarketPanel(opens=closes.iloc[:1], closes=closes)
    with pytest.raises(ValueError, match="ascending"):
        MarketPanel(opens=closes.iloc[::-1], closes=closes.iloc[::-1])


def test_a_name_without_an_open_keeps_its_order_until_it_trades():
    index = DAYS[:4]
    closes = pd.DataFrame({"A": [10.0, 10.0, 10.0, 10.0]}, index=index)
    opens = pd.DataFrame({"A": [10.0, np.nan, 11.0, 10.0]}, index=index)
    panel = MarketPanel(opens=opens, closes=closes)
    run = simulate_portfolio(panel, pd.DataFrame({"A": [0.5]}, index=index[:1]), cash=1_000.0)
    # sized at the decision close (50 shares), no open on bar 1: the buy
    # fills at bar 2's open of 11
    assert run.traded.tolist() == pytest.approx([0.0, 0.0, 550.0, 0.0])
    assert run.equity[-1] == pytest.approx(1_000.0 - 550.0 + 50 * 10.0)


# ---- rank tests -----------------------------------------------------------------------


def test_buckets_split_the_scored_names_equally():
    scores = _scores().iloc[:3]
    books, universe = bucket_targets(scores, 5, 5)
    held = sum((b > 0).astype(int) for b in books)
    scored = scores.notna().astype(int)
    pd.testing.assert_frame_equal(held, scored, check_dtype=False, check_freq=False)
    for t in range(3):
        sizes = [int((b.iloc[t] > 0).sum()) for b in books]
        assert max(sizes) - min(sizes) <= 1
        assert universe.iloc[t].sum() == pytest.approx(1.0)
    # bucket 1 holds the lowest values
    row = scores.iloc[0]
    assert row[books[0].iloc[0] > 0].max() < row[books[-1].iloc[0] > 0].min()


def test_a_bar_with_too_few_names_makes_no_decision():
    scores = _scores().iloc[:2].copy()
    scores.iloc[1, 3:] = np.nan
    books, universe = bucket_targets(scores, 5, 5)
    assert list(universe.index) == [scores.index[0]]


def test_a_rank_test_ranks_a_foresight_factor_and_reports_each_half(lake):
    model = CostModelSettings.realistic().build()
    panel = market_panel(lake, TICKERS, DAYS[0].date(), DAYS[-1].date())
    rows = decision_rows(panel.closes.index, EVERY)
    # perfect foresight: the next decision's return (a test only, never a factor)
    fwd = panel.opens.shift(-EVERY - 1) / panel.opens.shift(-1) - 1.0
    scores = fwd.reindex(rows)
    bench = panel.closes["T00.US"] / panel.closes["T00.US"].iloc[0]
    result = rank_test(
        scores,
        panel,
        options=RankTestOptions(n_buckets=5, min_names=5, gross=0.95, cash=100_000.0),
        cost_model=model,
        benchmark=bench,
        benchmark_name="T00.US",
    )
    assert result.status == "ok"
    assert result.top_bucket == 5
    assert [b.bucket for b in result.buckets] == [1, 2, 3, 4, 5]
    whole = {b.bucket: b.periods[0] for b in result.buckets}
    assert whole[5].yearly_return > whole[1].yearly_return
    assert result.spread["whole"] == pytest.approx(whole[5].yearly_return - whole[1].yearly_return)
    periods = [p.period for p in result.buckets[0].periods]
    assert periods == ["whole", "first_half", "second_half"]
    first, second = result.buckets[0].periods[1:]
    assert first.end == second.start
    uni = result.universe[0]
    assert uni.excess_universe == pytest.approx(0.0)
    assert whole[5].excess_universe == pytest.approx(whole[5].yearly_return - uni.yearly_return)
    bench_whole = result.benchmark_return["whole"]
    assert whole[5].excess_benchmark == pytest.approx(whole[5].yearly_return - bench_whole)
    assert 2.0 <= whole[5].names <= 3.0  # 12 names (some unscored) in 5 buckets
    assert whole[5].turnover > 0 and whole[5].costs > 0
    payload = result.to_dict()
    assert payload["buckets"][0]["periods"][0]["period"] == "whole"


def test_a_lower_is_better_factor_calls_bucket_one_the_top(lake):
    panel = market_panel(lake, TICKERS, DAYS[0].date(), DAYS[-1].date())
    rows = decision_rows(panel.closes.index, EVERY)
    result = rank_test(
        _scores().reindex(rows),
        panel,
        options=RankTestOptions(n_buckets=5),
        direction=-1,
    )
    assert result.top_bucket == 1
    assert math.isnan(result.benchmark_return["whole"])
    assert result.to_dict()["benchmark_return"]["whole"] is None


def test_static_ranks_trade_less_than_random_ranks(lake):
    panel = market_panel(lake, TICKERS, DAYS[0].date(), DAYS[-1].date())
    rows = decision_rows(panel.closes.index, EVERY)
    static = pd.DataFrame(
        np.tile(np.arange(len(TICKERS), dtype=float), (len(rows), 1)), index=rows, columns=TICKERS
    )
    opts = RankTestOptions(n_buckets=5)
    calm = rank_test(static, panel, options=opts)
    busy = rank_test(_scores().reindex(rows), panel, options=opts)
    assert calm.buckets[-1].periods[0].turnover < busy.buckets[-1].periods[0].turnover


def test_a_rank_test_without_enough_names_says_so(lake):
    panel = market_panel(lake, TICKERS, DAYS[0].date(), DAYS[-1].date())
    rows = decision_rows(panel.closes.index, EVERY)
    result = rank_test(
        _scores().reindex(rows).iloc[:, :3], panel, options=RankTestOptions(n_buckets=5)
    )
    assert result.status == "n/a"
    assert "at least 5" in result.note


def test_rank_test_options_are_checked():
    with pytest.raises(ValueError, match="n_buckets"):
        RankTestOptions(n_buckets=7)
    with pytest.raises(ValueError, match="gross"):
        RankTestOptions(gross=1.5)


# ---- parameter grids ------------------------------------------------------------------


def test_a_grid_runs_every_candidate_with_the_cost_model(lake):
    panel = market_panel(lake, TICKERS, DAYS[0].date(), DAYS[-1].date())
    grid = [
        {"lookback_days": 10, "skip_days": 0, "threshold": 0.0},
        {"lookback_days": 20, "skip_days": 0, "threshold": 0.0},
        {"lookback_days": "bad"},
    ]
    free = grid_backtest(Momentum, grid, panel, start=DAYS[30])
    costly = grid_backtest(
        Momentum, grid, panel, start=DAYS[30], cost_model=CostModelSettings.realistic().build()
    )
    assert [g.params for g in free] == grid
    assert free[2].run is None and free[2].error
    assert math.isnan(free[2].sharpe())
    for f, c in zip(free[:2], costly[:2], strict=True):
        assert f.run is not None and c.run is not None
        assert f.run.dates[0] == DAYS[30]
        assert c.run.costs.sum() > 0
        assert c.run.equity[-1] < f.run.equity[-1]


def test_the_speed_bench_runs_on_a_small_panel():
    from tools.rank_test_bench import run

    out = run(tickers=40, years=0.5, factors=1, buckets=5, every=21)
    assert out["decisions"] == 6 and len(out["seconds_per_factor"]) == 1
    assert out["peak_mb"] > 0
