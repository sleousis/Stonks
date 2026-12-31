"""The volatilities and history a pipeline backtest reads once per run equal
what each decision would work out from its own slice."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.history import VisibleHistory, VolTable
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.config import RiskPolicy
from stonks.core.types import Portfolio
from stonks.portfolio.pipeline import vols_from_history
from stonks.production.risk import entry_dates_from_fills
from stonks.strategies.examples.momentum import Momentum

DAYS = pd.bdate_range("2022-01-03", periods=700)
BARS = 260


def _frame(closes: np.ndarray, days: pd.DatetimeIndex = DAYS) -> pd.DataFrame:
    return pd.DataFrame({"close": closes, "volume": 1e6}, index=days[: len(closes)])


@pytest.fixture
def history() -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(7)
    walk = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, len(DAYS))))
    went_flat = walk.copy()
    went_flat[300:] = went_flat[300]
    hole = walk[::-1].copy()
    hole[[50, 400]] = np.nan
    return {
        "WALK": _frame(walk),
        "LATE": _frame(walk[:200], DAYS[450:]),
        "SHORT": _frame(walk[:30]),
        "FLAT": _frame(np.full(len(DAYS), 50.0)),
        "WENT_FLAT": _frame(went_flat),
        "HOLE": _frame(hole),
        "ZERO": _frame(np.where(np.arange(len(DAYS)) == 500, 0.0, walk)),
    }


@pytest.mark.filterwarnings("ignore:divide by zero")
def test_the_table_gives_each_days_own_volatility(history):
    table = VolTable(history, BARS)
    for day in [*DAYS[::37], DAYS[34], DAYS[35], DAYS[36], *DAYS[-3:]]:
        slices = {
            t: visible for t, f in history.items() if not (visible := f.loc[:day].tail(BARS)).empty
        }
        expected = vols_from_history(slices)
        found = table.on(day.date())
        assert list(found) == list(expected), day
        for ticker, vol in expected.items():
            assert found[ticker] == pytest.approx(vol, rel=1e-9), (ticker, day)


def test_a_later_split_changes_no_earlier_volatility(history):
    walk = history["WALK"]
    halved = walk.assign(close=walk["close"] / 2)
    day = DAYS[500].date()
    one = VolTable({"W": walk}, BARS).on(day)["W"]
    assert VolTable({"W": halved}, BARS).on(day)["W"] == pytest.approx(one, rel=1e-9)


def test_visible_history_cuts_only_the_names_a_rule_reads(history):
    cut: list[str] = []

    def rebase(ticker: str, frame: pd.DataFrame) -> pd.DataFrame:
        cut.append(ticker)
        return frame

    day = DAYS[300]
    seen = VisibleHistory(history, day.date(), BARS, rebase)
    assert set(seen) == {"WALK", "SHORT", "FLAT", "WENT_FLAT", "HOLE", "ZERO"}  # LATE: no bar yet
    assert len(seen) == 6
    assert seen.get("LATE") is None
    assert cut == []
    pd.testing.assert_frame_equal(seen["WALK"], history["WALK"].loc[:day].tail(BARS))
    assert seen["WALK"] is seen["WALK"]
    assert cut == ["WALK"]


# ---- in a backtest --------------------------------------------------------------


@pytest.fixture
def market(lake):
    rng = np.random.default_rng(3)
    days = pd.bdate_range("2025-06-02", "2026-03-20")
    for i, ticker in enumerate(("A.US", "B.US", "C.US")):
        closes = 50 * np.exp(np.cumsum(rng.normal(0.001, 0.01 * (i + 1), len(days))))
        lake.upsert_prices(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": [d.date() for d in days],
                    "open": closes,
                    "high": closes * 1.01,
                    "low": closes * 0.99,
                    "close": closes,
                    "adj_close": closes,
                    "volume": 1e6,
                }
            )
        )
    return lake


def _engine(lake, **config) -> Backtester:
    return Backtester(
        [Momentum({"lookback_days": 5, "threshold": 0.0, "allocation": 0.5})],
        SimulatedBroker(Portfolio(cash=10_000.0)),
        lake,
        BacktestConfig(
            start=date(2025, 12, 1),
            end=date(2026, 3, 20),
            universe=["A.US", "B.US", "C.US"],
            construction="inverse_vol",
            **config,
        ),
    )


def test_sizing_by_volatility_builds_no_history_frames(market, monkeypatch):
    built: list[str] = []
    real = Backtester._rebased

    def spy(self, ticker, frame):
        built.append(ticker)
        return real(self, ticker, frame)

    monkeypatch.setattr(Backtester, "_rebased", spy)
    report = _engine(market).run()
    assert report.equity_curve[-1] != 10_000.0  # it traded
    assert built == []


def test_a_run_equals_one_that_works_out_every_slice(market, monkeypatch):
    fast = _engine(market, risk=RiskPolicy()).run()
    monkeypatch.setattr(
        Backtester,
        "_vols_on",
        lambda self, as_of: vols_from_history(dict(self._history_until(as_of))),
    )
    monkeypatch.setattr(
        Backtester,
        "_entry_dates_now",
        lambda self: entry_dates_from_fills(
            (f.ticker, f.side, f.quantity, f.filled_at.date()) for f in self._broker.fills
        ),
    )
    slow = _engine(market, risk=RiskPolicy()).run()
    assert fast.equity_curve == pytest.approx(slow.equity_curve, rel=1e-9)
