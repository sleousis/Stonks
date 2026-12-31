"""Block scoring (REQ-LEAD-SPEED-5): a strategy scores every ticker and bar
in one call, with the same scores, orders and fills as one by one."""

from __future__ import annotations

import time
from typing import Any

import numpy as np
import pandas as pd
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Portfolio
from stonks.store.lake import DuckDBLake
from stonks.strategies import block as block_module
from stonks.strategies.block import BlockLookup, block_is_current, load_block
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from stonks.strategies.examples.donchian_breakout import DonchianBreakout
from stonks.strategies.examples.fixed_mix import FixedMix
from stonks.strategies.examples.ma_crossover import MACrossoverStrategy
from stonks.strategies.examples.momentum import Momentum

DAYS = pd.bdate_range("2023-01-02", periods=180)
TICKERS = ["A.US", "B.US", "C.US", "D.US"]
SPLIT_DAY = DAYS[90].date()


def _seed(lake: DuckDBLake, seed: int, *, split: bool) -> None:
    rng = np.random.default_rng(seed)
    rows = []
    for i, t in enumerate(TICKERS):
        steps = rng.normal(0.0004 * (i - 1), 0.02, len(DAYS))
        close = 40.0 * np.exp(np.cumsum(steps))
        if i == 3:  # a flat stretch: equal averages must stay equal
            close[20:70] = close[20]
        if split and i == 0:
            close[90:] = close[90:] / 4.0  # a 4-for-1 split on SPLIT_DAY
        opens = np.concatenate([[close[0]], close[:-1]]) * (1 + rng.normal(0, 0.003, len(DAYS)))
        rows.append(
            pd.DataFrame(
                {
                    "ticker": t,
                    "date": [d.date() for d in DAYS],
                    "open": opens,
                    "high": np.maximum(opens, close) * 1.01,
                    "low": np.minimum(opens, close) * 0.99,
                    "close": close,
                    "adj_close": close,
                    "volume": 1e7,
                }
            )
        )
    lake.upsert_prices(pd.concat(rows, ignore_index=True))
    for t in TICKERS:
        lake.con.execute("INSERT INTO instruments (id, asset_class) VALUES (?, 'equity')", [t])
    if split:
        lake.upsert_stock_splits(
            pd.DataFrame([{"ticker": "A.US", "date": SPLIT_DAY, "ratio": 4.0}])
        )


def _run(lake: DuckDBLake, strategy: Any, *, block: bool) -> tuple[Any, Backtester]:
    config = BacktestConfig(
        start=DAYS[5].date(),
        end=DAYS[-1].date(),
        universe=TICKERS,
        block_scoring=block,
    )
    broker = SimulatedBroker(Portfolio(cash=100_000.0), fee_per_trade=1.0)
    engine = Backtester([strategy], broker, lake, config)
    return engine.run(), engine


class _Recorder:
    """Wraps the engine's scorer so each one-by-one score is kept."""

    def __init__(self, engine: Backtester) -> None:
        self.seen: dict[tuple[str, Any], float | None] = {}
        original = engine._estimate

        def estimate(index: int, ticker: str, as_of: Any) -> float | None:
            value = original(index, ticker, as_of)
            self.seen[(ticker, as_of)] = value
            return value

        engine._estimate = estimate  # type: ignore[method-assign]


def _scores(lake: DuckDBLake, make: Any, *, block: bool) -> tuple[dict, Any]:
    strategy = make()
    config = BacktestConfig(
        start=DAYS[5].date(), end=DAYS[-1].date(), universe=TICKERS, block_scoring=block
    )
    broker = SimulatedBroker(Portfolio(cash=100_000.0), fee_per_trade=1.0)
    engine = Backtester([strategy], broker, lake, config)
    recorder = _Recorder(engine)
    report = engine.run()
    return recorder.seen, (report, engine)


def _fills(engine: Backtester) -> list[tuple]:
    return [
        (f.order_client_id, f.ticker, f.side, f.quantity, f.price, f.fee, f.filled_at)
        for f in engine._broker.fills
    ]


CASES = {
    "ma_crossover": lambda p: MACrossoverStrategy(
        {
            "fast": p["fast"],
            "slow": 25 + p["gap"],
            "interval": "1d",
            "ticker": p["ticker"],
        }
    ),
    "donchian": lambda p: DonchianBreakout(
        {"lookback": p["fast"] + 3, "interval": "1d", "ticker": p["ticker"]}
    ),
    "buy_and_hold": lambda p: BuyAndHold({"ticker": p["ticker"]}),
    "fixed_mix": lambda p: FixedMix({"mix": "A.US 60%, B.US 40%"}),
    "momentum": lambda p: Momentum(
        {"lookback_days": p["fast"] + 5, "skip_days": p["gap"] % 6, "threshold": 0.0}
    ),
}


@pytest.fixture(scope="module")
def lakes(tmp_path_factory):
    """Two seeds, each with and without a split: migrating a lake is the
    slow part, so the property draws one of these."""
    out = []
    for seed in (3, 11):
        for split in (False, True):
            lake = DuckDBLake(tmp_path_factory.mktemp("lake") / "lake.duckdb")
            lake.migrate()
            _seed(lake, seed, split=split)
            out.append(lake)
    yield out
    for lake in out:
        lake.close()


@pytest.mark.parametrize("name", sorted(CASES))
@settings(
    max_examples=8,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    which=st.integers(0, 3),
    fast=st.integers(2, 20),
    gap=st.integers(1, 40),
    ticker=st.sampled_from(TICKERS),
)
def test_block_matches_one_by_one(lakes, name, which, fast, gap, ticker):
    lake = lakes[which]
    params = {"fast": fast, "gap": gap, "ticker": ticker}
    one, (one_report, one_engine) = _scores(lake, lambda: CASES[name](params), block=False)
    many, (many_report, many_engine) = _scores(lake, lambda: CASES[name](params), block=True)
    assert many_engine._blocks[0] is not None, "the block path must be taken"
    assert one_engine._blocks[0] is None
    assert one.keys() == many.keys()
    assert any(v is not None for v in one.values()), "the case must score something"
    for key, value in one.items():
        if value is None:
            assert many[key] is None, key
        else:
            assert many[key] == pytest.approx(value, rel=1e-9, abs=1e-12), key
    assert _fills(many_engine) == _fills(one_engine)
    assert many_report.equity_curve == pytest.approx(one_report.equity_curve, rel=1e-12)


@pytest.mark.parametrize(("fast", "slow"), [(5, 30), (10, 26), (2, 27), (7, 41)])
def test_a_flat_price_is_no_crossing_whatever_was_paid_out_later(tmp_path, fast, slow):
    """Equal closes have equal averages. A dividend after the flat stretch
    scales the block's closes, and rounding alone must not open a trade."""
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    try:
        _seed(lake, 5, split=False)
        dividend = {"ticker": "D.US", "ex_date": DAYS[100].date(), "amount": 0.37}
        empty = dict.fromkeys(("pay_date", "record_date", "declaration_date"))
        lake.upsert_dividends(pd.DataFrame([{**dividend, "currency": "USD", **empty}]))

        def make() -> MACrossoverStrategy:
            return MACrossoverStrategy(
                {"fast": fast, "slow": slow, "interval": "1d", "ticker": "D.US"}
            )

        one, (_, one_engine) = _scores(lake, make, block=False)
        many, (_, many_engine) = _scores(lake, make, block=True)
        differ = [k for k in one if (one[k] is None) != (many[k] is None)]
        assert differ == []
        assert _fills(one_engine) == _fills(many_engine)
        flat = [
            v for (_, day), v in many.items() if DAYS[20 + slow] <= pd.Timestamp(day) < DAYS[70]
        ]
        assert all(v is None for v in flat)
    finally:
        lake.close()


def test_a_subclass_that_changes_the_one_by_one_path_scores_one_by_one(tmp_path):
    class Shifted(Momentum):
        def _lookback_return(self, ticker, as_of, lake):  # type: ignore[override]
            r = super()._lookback_return(ticker, as_of, lake)
            return None if r is None else r + 1.0

    class Stale(MACrossoverStrategy):
        def _evaluate(self, cache, ticker, as_of):  # type: ignore[override]
            return None

    assert not block_is_current(Shifted, "score_block", "_lookback_return")
    assert block_is_current(Momentum, "score_block", "_lookback_return")
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    try:
        _seed(lake, 1, split=False)
        _, engine = _run(lake, Shifted({"lookback_days": 10, "skip_days": 0}), block=True)
        assert engine._blocks == [None]
        stale = Stale({"fast": 3, "slow": 30, "interval": "1d", "ticker": "A.US"})
        assert stale.score_block(TICKERS, list(DAYS), lake) is None
    finally:
        lake.close()


def test_a_failing_block_falls_back_to_one_by_one(tmp_path):
    class Broken(Momentum):
        def score_block(self, tickers, stamps, lake):  # type: ignore[override]
            raise RuntimeError("boom")

        def _lookback_return(self, ticker, as_of, lake):  # type: ignore[override]
            return super()._lookback_return(ticker, as_of, lake)

    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    try:
        _seed(lake, 2, split=False)
        params = {"lookback_days": 10, "skip_days": 0}
        _, engine = _run(lake, Broken(params), block=True)
        _, plain = _run(lake, Momentum(params), block=False)
        assert engine._blocks == [None]
        assert _fills(engine) and _fills(engine) == _fills(plain)
    finally:
        lake.close()


def test_a_misshapen_block_is_refused():
    class Short(Momentum):
        def score_block(self, tickers, stamps, lake):  # type: ignore[override]
            return {"A.US": np.zeros(len(stamps) - 1)}

        def _lookback_return(self, ticker, as_of, lake):  # type: ignore[override]
            return None

    stamps = [d.to_pydatetime() for d in DAYS[:5]]
    assert load_block(Short({}), TICKERS, stamps, object()) is None


def test_lookup_reads_nan_and_unknown_as_no_score():
    stamps = [d.to_pydatetime() for d in DAYS[:2]]
    lookup = BlockLookup(stamps, {"A.US": np.array([np.nan, 0.5])})
    assert lookup.score("A.US", stamps[0]) is None
    assert lookup.score("A.US", stamps[1]) == 0.5
    assert lookup.score("B.US", stamps[1]) is None
    assert not lookup.has(DAYS[3].to_pydatetime())


def test_a_block_too_large_for_memory_scores_one_by_one(tmp_path, monkeypatch):
    monkeypatch.setattr(block_module, "MAX_BLOCK_CELLS", len(TICKERS) * 10)
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    try:
        _seed(lake, 4, split=False)
        params = {"lookback_days": 10, "skip_days": 0}
        _, engine = _run(lake, Momentum(params), block=True)
        _, plain = _run(lake, Momentum(params), block=False)
        assert engine._blocks == [None]
        assert _fills(engine) == _fills(plain)
    finally:
        lake.close()


def test_a_block_counts_as_scoring_in_the_time_split(tmp_path, monkeypatch):
    """REQ-LEAD-SPEED-6: block scoring is scoring, not everything else."""
    real = block_module.load_block

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(0.2)
        return real(*args, **kwargs)

    monkeypatch.setattr(block_module, "load_block", slow)
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        _seed(lake, 3, split=False)
        report, _ = _run(lake, Momentum({"lookback_days": 10, "skip_days": 0}), block=True)
    assert report.timing is not None and report.timing.scoring >= 0.2
