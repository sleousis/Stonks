"""Bars of many tickers are adjusted as whole columns (REQ-UNIV-SCR-12), with
the factors each ticker gets on its own."""

from __future__ import annotations

import numpy as np
import pandas as pd

from stonks.core.corporate_actions import Dividend, Split
from stonks.factors.engine import prepare_bars
from stonks.features.price_adjustment import SeriesAdjustment, many_series_factors


class _Actions:
    def __init__(self, events):
        self._events = events

    def for_ticker(self, ticker):
        return self._events.get(ticker, [])


def test_prepared_bars_are_the_ones_each_ticker_has_alone():
    rng = np.random.default_rng(3)
    days = pd.bdate_range("2024-01-01", periods=15)
    events = {"B": [Split("B", days[7].date(), 2.0), Dividend("B", days[4].date(), 0.5)]}
    parts = []
    for name in ("C", "A", "B"):
        close = rng.uniform(10, 20, len(days))
        parts.append(
            pd.DataFrame(
                {
                    "ticker": name,
                    "timestamp": days,
                    "open": close,
                    "high": close + 1,
                    "low": close - 1,
                    "close": close,
                    "adj_close": close * np.linspace(0.8, 1.0, len(days)),
                    "volume": 1000.0,
                }
            )
        )
    mixed = pd.concat(parts).sample(frac=1.0, random_state=1)
    got = prepare_bars(mixed, _Actions(events))
    assert len(got) == 45
    for part in parts:
        name = part["ticker"].iloc[0]
        one = SeriesAdjustment.build(part, events.get(name, []))
        rows = got[got["ticker"] == name]
        assert list(rows["timestamp"]) == list(days)
        np.testing.assert_array_equal(rows["pf"], one.price)
        np.testing.assert_array_equal(rows["vf"], one.volume)
        np.testing.assert_allclose(rows["close"], part["close"] * one.price)
        np.testing.assert_allclose(rows["volume"], 1000.0 * one.volume)
    bare = prepare_bars(mixed.drop(columns="adj_close"))
    assert (bare["pf"] == 1).all() and (bare["vf"] == 1).all()


def test_many_series_factors_are_the_single_series_ones():
    rng = np.random.default_rng(9)
    days = pd.bdate_range("2024-01-01", periods=12)
    events = {
        1: [Dividend("B", days[4].date(), 0.5), Split("B", days[7].date(), 2.0)],
        2: [Split("C", days[0].date(), 2.0)],  # before the first bar: nothing to adjust
    }
    parts = []
    for code in range(6):
        close = rng.uniform(10, 20, len(days))
        adj = close * np.linspace(0.8, 1.0, len(days))
        if code == 3:
            adj = close * 0.9  # one constant ratio is the identity
        if code == 4:
            adj[:] = np.nan
        if code == 5:
            adj[[0, 5, 11]] = np.nan
        parts.append(
            pd.DataFrame({"code": code, "timestamp": days, "close": close, "adj_close": adj})
        )
    frame = pd.concat(parts, ignore_index=True)
    price, volume = many_series_factors(
        frame["code"].to_numpy(),
        frame["timestamp"].to_numpy(dtype="datetime64[us]"),
        frame["close"].to_numpy(),
        frame["adj_close"].to_numpy(),
        lambda code: events.get(code, []),
    )
    for code, rows in frame.groupby("code"):
        one = SeriesAdjustment.build(rows.reset_index(drop=True), events.get(int(code), []))
        ones = np.ones(len(rows))
        np.testing.assert_array_equal(price[rows.index], ones if one.price is None else one.price)
        np.testing.assert_array_equal(
            volume[rows.index], ones if one.volume is None else one.volume
        )
