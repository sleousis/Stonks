"""Who was a member on which day: one rule for prices, statement factors and
style factors, whose cost grows with the rows and not with members times
rows."""

from __future__ import annotations

import time
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.factors.engine import member_grid, members_on, membership_frame, prepare_bars

DAYS = pd.bdate_range("2024-01-01", periods=60)
SPANS = {
    "OPEN": [(date(2024, 1, 10), None)],
    "CLOSED": [(date(2023, 1, 1), date(2024, 2, 1))],
    "TWICE": [(date(2024, 1, 3), date(2024, 1, 15)), (date(2024, 2, 1), date(2024, 2, 20))],
    "OVERLAP": [(date(2024, 1, 3), date(2024, 1, 20)), (date(2024, 1, 10), None)],
    "GONE": [(date(2020, 1, 1), date(2021, 1, 1))],
    "ELSEWHERE": [(date(2024, 1, 1), None)],
}
NAMES = ["OPEN", "CLOSED", "TWICE", "OVERLAP", "GONE", "NEVER"]


def _expected(ticker: str, stamp: pd.Timestamp) -> bool:
    day = stamp.date()
    return any(lo <= day and (hi is None or day < hi) for lo, hi in SPANS.get(ticker, []))


@pytest.mark.parametrize("hour", [0, 15])
def test_members_on_follows_open_closed_and_repeated_spans(hour):
    stamps = DAYS + pd.Timedelta(hours=hour)
    pairs = [(t, s) for t in NAMES for s in stamps]
    order = np.random.default_rng(2).permutation(len(pairs))
    tickers = [pairs[k][0] for k in order]
    when = [pairs[k][1] for k in order]
    got = members_on(membership_frame(SPANS), tickers, when)
    assert got.tolist() == [_expected(t, s) for t, s in zip(tickers, when, strict=True)]
    assert 0 < got.sum() < len(got)


def test_member_grid_has_a_row_per_day_and_a_column_per_name():
    grid = member_grid(membership_frame(SPANS), NAMES, DAYS)
    assert grid.shape == (len(DAYS), len(NAMES))
    assert grid.tolist() == [[_expected(t, s) for t in NAMES] for s in DAYS]


def test_everyone_is_a_member_without_spans_and_nobody_with_none():
    assert members_on(None, ["A", "B"], DAYS[:2]).tolist() == [True, True]
    assert members_on(membership_frame({}), ["A", "B"], DAYS[:2]).tolist() == [False, False]
    assert members_on(membership_frame(SPANS), [], []).tolist() == []
    assert member_grid(None, NAMES, DAYS).all()
    assert member_grid(membership_frame(SPANS), NAMES, DAYS[:0]).shape == (0, len(NAMES))


def _bars(names: int, days: int) -> pd.DataFrame:
    stamps = pd.bdate_range("2019-01-01", periods=days)
    frame = pd.DataFrame(
        {
            "ticker": np.repeat([f"N{i:03d}.US" for i in range(names)], days),
            "timestamp": np.tile(stamps.to_numpy(), names),
        }
    )
    for column in ("open", "high", "low", "close", "adj_close", "volume"):
        frame[column] = 10.0
    return frame


def test_a_big_universe_does_not_compare_every_bar_with_every_member():
    """Half a million bars of 400 members: over 15 seconds when each member
    is compared with every bar, well under one when it is not."""
    bars = _bars(400, 1250)
    spans = {t: [(date(2020, 1, 1), None)] for t in bars["ticker"].unique()}
    without = time.perf_counter()
    prepare_bars(bars)
    without = time.perf_counter() - without
    started = time.perf_counter()
    prepared = prepare_bars(bars, None, membership_frame(spans))
    assert time.perf_counter() - started < without * 3 + 3
    assert prepared["member"].to_numpy().sum() == (bars["timestamp"] >= "2020-01-01").sum()
