"""Bars of 1, 5, 15 and 30 seconds from stored trades (REQ-LEAD-TICK-3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.stream import TradeTick
from stonks.raw_trades.bars import SECOND_STEPS, bars_from_trades, merge_bars
from stonks.streaming.bars import BarBuilder

START = datetime(2026, 12, 21, 14, 30, tzinfo=UTC)


def _random_trades(seed: int, n: int = 3_000, *, fractions: bool = False) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    at = np.sort(rng.integers(0, 10 * 60 * 1000, n))  # ten minutes, ties included
    size = rng.integers(1, 400, n).astype(float)
    if fractions:
        size = np.round(size / 7.0, 8)
    return pd.DataFrame(
        {
            "timestamp": pd.to_datetime(START.replace(tzinfo=None))
            + pd.to_timedelta(at, unit="ms"),
            "price": np.round(100 + np.cumsum(rng.normal(0, 0.01, n)), 2),
            "size": size,
            "seq": np.arange(n),
        }
    )


@pytest.mark.parametrize("seconds", SECOND_STEPS)
@pytest.mark.parametrize("fractions", [False, True])
@pytest.mark.parametrize("seed", range(5))
def test_sixty_seconds_of_them_are_exactly_the_minute(
    seed: int, fractions: bool, seconds: int
) -> None:
    trades = _random_trades(seed, fractions=fractions)
    minutes = bars_from_trades(trades, 60)
    added_up = merge_bars(bars_from_trades(trades, seconds), 60)
    pd.testing.assert_frame_equal(added_up, minutes, check_exact=True)


@pytest.mark.parametrize("fractions", [False, True])
def test_the_minute_is_the_live_stream_s_minute(fractions: bool) -> None:
    trades = _random_trades(11, fractions=fractions)
    builder = BarBuilder()
    live = []
    for row in trades.itertuples(index=False):
        at = row.timestamp.to_pydatetime().replace(tzinfo=UTC)
        live += builder.on_event(TradeTick("X.US", at, row.price, row.size))
    live += builder.drain()
    built = bars_from_trades(trades, 60)
    assert len(built) == len(live) == 10
    for bar, row in zip(live, built.itertuples(index=False), strict=True):
        assert (bar.open, bar.high, bar.low, bar.close) == (row.open, row.high, row.low, row.close)
        assert bar.volume == round(row.volume)
        assert bar.timestamp.replace(tzinfo=None) == row.timestamp


def test_a_bar_starts_on_the_clock_and_a_quiet_stretch_has_none() -> None:
    base = START.replace(tzinfo=None)
    trades = pd.DataFrame(
        {
            "timestamp": [base + timedelta(seconds=s) for s in (16, 17, 44)],
            "price": [10.0, 12.0, 11.0],
            "size": [1.0, 2.0, 3.0],
            "seq": [0, 1, 2],
        }
    )
    bars = bars_from_trades(trades, 15)
    assert [t.second for t in bars["timestamp"]] == [15, 30]
    assert bars.iloc[0][["open", "high", "low", "close", "volume", "trades"]].tolist() == [
        10.0,
        12.0,
        10.0,
        12.0,
        3.0,
        2,
    ]


def test_no_trades_no_bars_and_only_the_four_steps() -> None:
    empty = _random_trades(0).head(0)
    assert bars_from_trades(empty, 5).empty
    assert merge_bars(bars_from_trades(empty, 5), 60).empty
    with pytest.raises(ValueError, match="not built"):
        bars_from_trades(empty, 10)


def test_a_strategy_still_cannot_decide_below_one_minute() -> None:
    """LEAD19: seconds are for charts and fills."""
    for code in ("1s", "5s", "15s", "30s"):
        with pytest.raises(ValueError):
            Interval.parse(code)
