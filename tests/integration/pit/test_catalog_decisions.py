"""No catalogued strategy changes a decision because of a planted future
(REQ-DATA-PIT-10, P12).

``tests/unit/test_pit_catalog.py`` compares the score of one day. This suite
runs every strategy the catalog finds through the real backtest engine, the
code a lab run uses, on two lakes with one past. The second lake also holds
rows dated after the last decision (``tests/fixtures/planted_lake.py``).
Every score, every order and the book at the end must be the same. A new
strategy joins the suite by being in the catalog.

Strategies that only trade minute bars run over sessions of minute bars, and
their planted rows are the rest of the last session.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import numpy as np
import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.lab.catalog import strategy_catalog
from stonks.lab.dataset import LabDataset
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples.momentum import Momentum
from tests.fixtures.pit import underlying
from tests.fixtures.planted_lake import DATES, N_PAST, TICKERS, D, build_lake, default_factory
from tests.minute_bars import minute_bar, minute_lake, session_frame

CATALOG = strategy_catalog()
#: The first of the daily decisions: 60 sessions up to the last one.
FIRST = DATES[N_PAST - 60].to_pydatetime()
#: The last day a model may be trained on.
FIT = DATES[N_PAST - 61].date()
SESSIONS = [date(2024, 7, d) for d in (8, 9, 10, 11, 12)]
MINUTE_TICKERS = ["A.US", "B.US"]
#: The last minute decision: 200 minutes into the last session.
LAST_MINUTE = minute_bar("A.US", SESSIONS[-1], 200)
#: Parameters that let a strategy act on these small lakes: the names it
#: reads by default, shorter look-backs and looser patterns.
SETUP: dict[str, dict[str, Any]] = {
    "dual_momentum": {
        "us_equity": "A.US",
        "ex_us_equity": "B.US",
        "cash": "SPY.US",
        "bond": "C.US",
    },
    "earnings_drift": {"min_peers": 5, "peer_days": 365, "buckets": 3},
    "fixed_mix": {"mix": "A.US 60%, C.US 40%", "rhythm": "weekly"},
    "flag_pennant": {"order": 3, "variant": "trendline"},
    "harmonic_xabcd": {"sigma": 0.005, "err_thresh": 0.75},
    "head_shoulders": {"order": 2, "early_find": True},
    "intramarket_difference": {"reference_ticker": "B.US", "atr_lookback": 24},
    "learning_ranker": {
        "factors": "classic",
        "top_pct": 0.5,
        "max_iter": 10,
        "min_samples_leaf": 5,
        "horizon_bars": 5,
        "cv_folds": 0,
    },
    "market_profile_sr": {"lookback": 100, "atr_mult": 1.0, "prom_thresh": 0.1},
    "market_switch": {
        "watch": "SPY.US",
        "days": 20,
        "hold_when_yes": "A.US, B.US",
        "hold_when_no": "C.US",
        "how_much": "calmer",
    },
    "pairs_reversion": {"pairs": "A.US:C.US", "formation_bars": 40, "entry_z": 1.0},
    "pip_miner": {"k_min": 2, "k_max": 6},
    "quant_value": {"value_pct": 1.0, "forensic_drop_pct": 0.0, "altman_z_min": 0.0},
    "rsi_pca": {"long_quantile": 0.8},
    "trendline_meta_label": {
        "lookback": 24,
        "atr_lookback": 50,
        "n_estimators": 10,
        "cv_folds": 0,
    },
    "volatility_hawkes": {"quantile_lookback": 24, "norm_lookback": 50},
    "vsa": {"norm_lookback": 48, "threshold": 0.5, "mode": "expansion"},
}

#: Strategies that find nothing to trade here. The suite still proves that a
#: planted row does not wake them. Any other strategy that never answers
#: fails the suite, so a new one cannot join without being tested.
QUIET: dict[str, str] = {
    "flag_pennant": "needs a flag pattern the random walk does not draw",
    "investments_swing": "needs a full swing setup with a market trend and sector funds",
    "quant_value": "needs years of annual reports",
}


@dataclass
class Decisions:
    """What a strategy answered and ordered in one run."""

    scores: dict[tuple[datetime, str], Any] = field(default_factory=dict)
    orders: list[tuple[Any, ...]] = field(default_factory=list)
    positions: dict[str, float] = field(default_factory=dict)
    equity: list[float] = field(default_factory=list)


def _factory(name: str) -> Any:
    cls = CATALOG[name]
    params = {**dict(default_factory(cls)().params), **SETUP.get(name, {})}
    return lambda: cls(params)


def _interval(factory: Any) -> Interval:
    code = str(factory().params.get("interval") or "1d")
    return Interval.parse(code)


def _run(factory: Any, lake: DuckDBLake, *, blocks: bool = True) -> Decisions:
    """Run the strategy up to the last decision and record every answer,
    whether it scores one ticker at a time or in a block."""
    interval = _interval(factory)
    strategy = factory()
    if not interval.is_intraday:  # a model is trained on the bars before the first decision
        strategy.fit(LabDataset(lake, list(TICKERS[:3]), DATES[0].date(), D.date(), train_end=FIT))
    out = Decisions()
    score, decide = strategy.estimate_return, strategy.decide

    def scored(ticker: str, as_of: Any, view: Any) -> Any:
        try:
            answer = score(ticker, as_of, view)
        except Exception as exc:
            out.scores[(as_of, ticker)] = f"error: {type(exc).__name__}"
            raise
        out.scores[(as_of, ticker)] = answer
        return answer

    def decided(picks: Any, portfolio: Any, prices: Any, as_of: Any) -> Any:
        orders = decide(picks, portfolio, prices, as_of)
        out.orders += [(as_of, o.ticker, o.side, o.quantity) for o in orders]
        return orders

    def scored_block(tickers: Any, stamps: Any, view: Any) -> Any:
        block = score_block(tickers, stamps, view)
        for ticker, column in (block or {}).items():
            for as_of, value in zip(stamps, column, strict=True):
                out.scores[(as_of, ticker)] = None if np.isnan(value) else float(value)
        return block

    strategy.estimate_return, strategy.decide = scored, decided
    score_block = getattr(strategy, "score_block", None)
    if score_block is not None:
        strategy.score_block = scored_block
    start, end, names = FIRST, D, TICKERS
    if interval.is_intraday:
        start = minute_bar("A.US", SESSIONS[0], 0)
        end, names = LAST_MINUTE, MINUTE_TICKERS
    broker = SimulatedBroker(Portfolio(cash=100_000.0))
    config = BacktestConfig(
        start=start, end=end, universe=names, interval=interval, block_scoring=blocks
    )
    report = Backtester([strategy], broker, lake, config).run()
    out.positions = dict(broker.fetch_portfolio().positions)
    out.equity = list(report.equity_curve)
    return out


def _minutes(future: bool) -> DuckDBLake:
    frames = []
    for i, ticker in enumerate(MINUTE_TICKERS):
        for s, day in enumerate(SESSIONS):
            rng = np.random.default_rng(100 * i + s)
            drift = 0.0004 if s % 2 == 0 else -0.0004
            path = 50.0 * np.exp(np.cumsum(rng.normal(drift, 0.0015, 390)))
            volume = np.where(np.arange(390) < 60, 50_000.0, 10_000.0)
            if day == SESSIONS[-1]:
                path[201:] = 500.0 if i == 0 else 0.5
            frame = session_frame(ticker, day, lambda m, p=path: float(p[m]), volume=volume)
            if day == SESSIONS[-1] and not future:
                frame = frame[frame["timestamp"] <= LAST_MINUTE]
            frames.append(frame)
    return minute_lake(frames)


@pytest.fixture(scope="module")
def daily_lakes() -> Iterator[tuple[DuckDBLake, DuckDBLake]]:
    past, planted = build_lake(False), build_lake(True)
    yield past, planted
    past.close()
    planted.close()


@pytest.fixture(scope="module")
def minute_lakes() -> Iterator[tuple[DuckDBLake, DuckDBLake]]:
    past, planted = _minutes(False), _minutes(True)
    yield past, planted
    past.close()
    planted.close()


def _lakes(request: pytest.FixtureRequest, factory: Any) -> tuple[DuckDBLake, DuckDBLake]:
    name = "minute_lakes" if _interval(factory).is_intraday else "daily_lakes"
    return request.getfixturevalue(name)


@pytest.mark.parametrize("name", sorted(CATALOG))
def test_planted_future_rows_change_no_decision(name: str, request) -> None:
    factory = _factory(name)
    # a strategy that scores in blocks is also run one ticker at a time, the
    # way the daily run asks it
    for blocks in (True, False) if hasattr(CATALOG[name], "score_block") else (True,):
        past, planted = (_run(factory, lake, blocks=blocks) for lake in _lakes(request, factory))
        assert past.scores, f"{name} was never asked for a score"
        answers = [v for v in past.scores.values() if v is not None]
        assert answers or name in QUIET, f"{name} never answered: give it a SETUP that makes it act"
        assert planted.scores == past.scores
        assert planted.orders == past.orders
        assert planted.positions == past.positions
        assert planted.equity == past.equity


def _whole_return(ticker: str, lake: Any) -> float | None:
    """The return after the last decision, which no strategy may see."""
    whole = underlying(lake).get_bars(ticker, Interval.DAY_1, DATES[0], DATES[-1])
    if whole.empty:
        return None
    return float(whole["close"].iloc[-1] / whole["close"].iloc[N_PAST - 1] - 1.0)


class _BlockCheat(Momentum):
    """Momentum whose block reads the raw lake through the view."""

    def score_block(self, tickers: Any, stamps: Any, lake: Any) -> Any:
        after = {ticker: _whole_return(ticker, lake) for ticker in tickers}
        return {
            ticker: np.full(len(stamps), np.nan if value is None else value)
            for ticker, value in after.items()
        }


class _Cheat(Momentum):
    """Momentum that looks through the point-in-time view at the raw lake."""

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        return _whole_return(ticker, lake)


@pytest.mark.parametrize("cheat", [_Cheat, _BlockCheat])
def test_the_suite_catches_a_strategy_that_reads_the_planted_rows(cheat, daily_lakes) -> None:
    past, planted = (_run(lambda: cheat({}), lake) for lake in daily_lakes)
    assert planted.scores != past.scores
    assert planted.orders != past.orders


def test_every_quiet_strategy_is_in_the_catalog() -> None:
    assert set(QUIET) | set(SETUP) <= set(CATALOG)
