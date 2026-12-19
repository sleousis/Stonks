"""A futures backtest: signals from a continuous series, fills and rolls on
dated contracts, roll cost on its own line, and no look-ahead
(REQ-LEAD-FUT-2)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pandas as pd
import pytest

from stonks.futures.backtest import continuous_series, run_futures_backtest
from tests.unit.futures_fixtures import contract, prices

SYMBOLS = ["ESH25", "ESM25", "ESU25", "ESZ25"]


def trend(series: pd.Series) -> float:
    """Long when the series is above its 20-session mean, else short."""
    if len(series) < 20:
        return 0.0
    return 1.0 if series.iloc[-1] > series.iloc[-20:].mean() else -0.5


def test_fills_and_marks_use_dated_contracts_and_rolls_have_their_own_cost() -> None:
    contracts = [contract(s) for s in SYMBOLS]
    result = run_futures_backtest(contracts, prices(SYMBOLS), trend, cash=200_000.0)
    traded = {f.symbol for f in result.fills}
    assert traded <= set(SYMBOLS)
    rolled = [r for r in result.rolls if r.status == "rolled"]
    assert [(r.symbol, r.into) for r in rolled] == [
        ("ESH25", "ESM25"),
        ("ESM25", "ESU25"),
        ("ESU25", "ESZ25"),
    ]
    roll_fills = [f for f in result.fills if f.kind == "roll"]
    assert result.roll_cost == pytest.approx(sum(f.cost for f in roll_fills))
    assert result.roll_cost > 0
    assert result.trade_cost == pytest.approx(
        sum(f.cost for f in result.fills if f.kind == "trade")
    )
    summary = result.summary()
    assert summary["roll_cost"] == result.roll_cost
    assert summary["gross_pnl"] - summary["trade_cost"] - summary["roll_cost"] == pytest.approx(
        summary["net_pnl"]
    )


def test_every_roll_happens_at_least_three_sessions_before_the_deadline() -> None:
    contracts = {s: contract(s) for s in SYMBOLS}
    result = run_futures_backtest(list(contracts.values()), prices(SYMBOLS), trend)
    for f in result.fills:
        deadline = contracts[f.symbol].deadline
        left = len(pd.bdate_range(f.day, deadline)) - 1
        assert left >= 3, f"{f.symbol} filled {left} sessions before its deadline"


def test_the_continuous_series_has_no_jump_at_a_roll() -> None:
    contracts = [contract(s) for s in SYMBOLS]
    frame = prices(SYMBOLS)
    series, fronts = continuous_series(contracts, frame)
    changes = series.pct_change().dropna().abs()
    switch = fronts.ne(fronts.shift()).iloc[1:]
    # The day after a switch moves like any other day (the carry gap is not in it).
    assert changes[switch[switch].index].max() < 0.05


def test_adding_later_sessions_and_contracts_changes_no_past_signal() -> None:
    cut = pd.Timestamp(date(2025, 7, 31))
    early_symbols = ["ESH25", "ESM25", "ESU25"]
    early = prices(early_symbols + ["ESZ25"]).loc[:cut, early_symbols]
    # ESZ25 is listed after the cut: before it, it has no price.
    early_contracts = [contract(s) for s in early_symbols]
    later_contracts = [contract(s) for s in [*SYMBOLS, "ESH26"]]
    full = prices([*SYMBOLS, "ESH26"])
    full.loc[:cut, ["ESZ25", "ESH26"]] = float("nan")

    a = run_futures_backtest(early_contracts, early, trend)
    b = run_futures_backtest(later_contracts, full, trend)
    pd.testing.assert_series_equal(a.signals, b.signals.loc[:cut])
    pd.testing.assert_series_equal(a.continuous, b.continuous.loc[:cut])
    pd.testing.assert_series_equal(a.equity, b.equity.loc[:cut])


def test_more_than_one_root_is_refused() -> None:
    other = replace(contract("ESH25"), symbol="NQH25", root="NQ")
    with pytest.raises(ValueError, match="one root"):
        run_futures_backtest([contract("ESH25"), other], prices(["ESH25"]), trend)


def test_a_signal_fills_at_the_next_session_never_the_same_one() -> None:
    frame = prices(["ESH25"]).loc[: pd.Timestamp(date(2025, 2, 28))]
    flip = frame.index[10]

    def late_long(series: pd.Series) -> float:
        return 1.0 if series.index[-1] >= flip else 0.0

    result = run_futures_backtest([contract("ESH25")], frame, late_long)
    first = min(f.day for f in result.fills)
    assert first == frame.index[11].date()
