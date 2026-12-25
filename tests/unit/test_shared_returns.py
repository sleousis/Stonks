"""The one reader of daily returns (REQ-BOOKS-TOG-2): adjusted closes from
the lake, days every name shares, and a plain reason for each name left out."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.fx.rates import FxRates
from stonks.fx.valuation import closes_in_base
from stonks.portfolio.returns import (
    MIN_SHARED_DAYS,
    adjusted_closes,
    daily_returns,
    shared_returns,
)

DAYS = pd.bdate_range("2026-01-01", periods=120)


def _walk(seed: int, index: pd.DatetimeIndex = DAYS) -> pd.Series:
    rng = np.random.default_rng(seed)
    return pd.Series(100.0 * np.exp(np.cumsum(rng.normal(0, 0.01, len(index)))), index=index)


def _frame(**series: pd.Series) -> pd.DataFrame:
    return pd.DataFrame({k.replace("_", "."): v for k, v in series.items()}).sort_index()


# ---- the reader ----------------------------------------------------------------------


def test_the_reader_takes_adjusted_closes_and_falls_back_to_the_raw_one(lake) -> None:
    lake.upsert_prices(
        pd.DataFrame(
            {
                "ticker": ["A.US"] * 3 + ["B.US"] * 3,
                "date": [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 5)] * 2,
                "open": 1.0,
                "high": 1.0,
                "low": 1.0,
                "close": [100.0, 50.0, 55.0, 10.0, 11.0, 12.0],
                # a 2:1 split on the second day is not a loss of half
                "adj_close": [50.0, 50.0, 55.0, None, None, None],
                "volume": 1.0,
            }
        )
    )
    closes = adjusted_closes(lake, ["A.US", "B.US", "NONE.US"], date(2026, 1, 1), date(2026, 1, 5))
    assert list(closes.columns) == ["A.US", "B.US"]
    assert closes["A.US"].tolist() == [50.0, 50.0, 55.0]
    assert closes["B.US"].tolist() == [10.0, 11.0, 12.0]
    assert daily_returns(closes)["A.US"].tolist() == pytest.approx([0.0, 0.1])
    # both ends are included, and nothing outside them is read
    inner = adjusted_closes(lake, ["A.US"], date(2026, 1, 2), date(2026, 1, 2))
    assert [d.date() for d in inner.index] == [date(2026, 1, 2)]


def test_the_reader_of_nothing_is_empty(lake) -> None:
    assert adjusted_closes(lake, [], date(2026, 1, 1), date(2026, 1, 5)).empty
    assert adjusted_closes(lake, ["A.US"], date(2026, 1, 1), date(2026, 1, 5)).empty
    assert daily_returns(pd.DataFrame()).empty


# ---- shared days ---------------------------------------------------------------------


def test_every_return_spans_the_same_days() -> None:
    """Crypto trades at weekends and a share does not. Its Friday to Monday
    move must meet the share's Friday to Monday move, not Sunday to Monday."""
    every_day = pd.date_range(DAYS[0], DAYS[-1], freq="D")
    coin, share = _walk(1, every_day), _walk(2)
    shared = shared_returns(_frame(COIN_CC=coin, SHARE_US=share))
    assert not shared.left_out
    assert len(shared.returns) == len(DAYS) - 1
    monday = next(d for d in DAYS[5:] if d.weekday() == 0)
    friday = monday - timedelta(days=3)
    assert shared.returns.loc[monday, "COIN.CC"] == pytest.approx(coin[monday] / coin[friday] - 1)
    assert shared.first_day == DAYS[0].date() and shared.last_day == DAYS[-1].date()


def test_a_short_history_is_left_out_with_its_days_not_guessed() -> None:
    young = _walk(3).iloc[-20:]
    shared = shared_returns(_frame(OLD_US=_walk(1), ALSO_US=_walk(2), NEW_US=young))
    out = shared.left_out["NEW.US"]
    assert (out.reason, out.days, out.needed) == ("short_history", 19, MIN_SHARED_DAYS)
    assert out.first_day == DAYS[100].date()
    assert list(shared.returns.columns) == ["ALSO.US", "OLD.US"]
    assert len(shared.returns) == 119


def test_a_name_that_starts_past_the_middle_is_left_out() -> None:
    """One holding bought after its listing in autumn must not cut a year for
    all the others down to a few weeks."""
    late = _walk(3).iloc[65:]
    shared = shared_returns(_frame(A_US=_walk(1), B_US=_walk(2), LATE_US=late))
    out = shared.left_out["LATE.US"]
    assert (out.reason, out.first_day, out.days) == ("starts_late", DAYS[65].date(), 54)
    assert len(shared.returns) == 119


def test_a_name_with_no_price_and_one_that_stopped_trading_say_so() -> None:
    gone = _walk(3).iloc[:80]
    closes = _frame(A_US=_walk(1), B_US=_walk(2), GONE_US=gone)
    shared = shared_returns(closes, asked=["A.US", "B.US", "GONE.US", "NONE.US"])
    assert shared.left_out["NONE.US"].reason == "no_prices"
    assert shared.left_out["GONE.US"].reason == "stopped"
    assert shared.left_out["GONE.US"].last_day == DAYS[79].date()
    assert shared.last_day == DAYS[-1].date()


def test_names_that_trade_on_other_days_are_dropped_until_enough_are_shared() -> None:
    """Two names on odd days and one on even days share nothing: the one that
    costs the others most goes."""
    odd, even = DAYS[::2], DAYS[1::2]
    closes = _frame(A_US=_walk(1, odd), B_US=_walk(2, odd), C_US=_walk(3, even))
    shared = shared_returns(closes)
    assert shared.left_out["C.US"].reason == "few_shared_days"
    assert len(shared.returns) == len(odd) - 1


def test_the_name_that_shortens_the_period_is_named() -> None:
    late = _walk(3).iloc[40:]
    shared = shared_returns(_frame(A_US=_walk(1), B_US=_walk(2), LATE_US=late))
    assert shared.first_day == DAYS[40].date()
    assert shared.limited_by == ("LATE.US",)
    assert shared_returns(_frame(A_US=_walk(1), B_US=_walk(2))).limited_by == ()


def test_a_market_that_opens_a_few_days_later_limits_nothing() -> None:
    """The period starts on a Saturday, when only the coin has a price. The
    shares did not start late, so none of them is named."""
    every_day = pd.date_range("2026-01-03", periods=120, freq="D")
    work_days = every_day[every_day.day_of_week < 5]
    closes = _frame(COIN_CC=_walk(1, every_day), SHARE_US=_walk(2, work_days))
    shared = shared_returns(closes)
    assert shared.first_day == date(2026, 1, 5)
    assert shared.limited_by == ()


def test_a_price_of_zero_or_less_is_no_price() -> None:
    bad = _walk(2)
    bad.iloc[50] = 0.0
    shared = shared_returns(_frame(A_US=_walk(1), B_US=bad))
    assert len(shared.returns) == len(DAYS) - 2
    assert np.isfinite(shared.returns.to_numpy()).all()


def test_too_few_days_for_anybody_gives_no_returns() -> None:
    short = DAYS[:30]
    shared = shared_returns(_frame(A_US=_walk(1, short), B_US=_walk(2, short)))
    assert shared.returns.empty
    assert shared.first_day is None
    assert {o.reason for o in shared.left_out.values()} == {"short_history"}
    assert shared.left_out["A.US"].needed == MIN_SHARED_DAYS


# ---- currencies ----------------------------------------------------------------------


def test_closes_are_converted_with_the_rate_of_each_day() -> None:
    days = pd.bdate_range("2026-03-02", periods=3)
    closes = pd.DataFrame({"VOD.LSE": [100.0, 100.0, 100.0], "A.US": [1.0, 2.0, 3.0]}, index=days)
    fx = FxRates(
        [("GBP", "USD", d.date(), r) for d, r in zip(days, (1.20, 1.26, 1.26), strict=True)]
    )
    out, missing = closes_in_base(closes, {"VOD.LSE": "GBX", "A.US": "USD"}, "USD", fx)
    assert missing == []
    # pence, and the pound's own move is part of the return
    assert out["VOD.LSE"].tolist() == pytest.approx([1.20, 1.26, 1.26])
    assert out["A.US"].tolist() == [1.0, 2.0, 3.0]


def test_a_rate_over_a_week_old_converts_nothing() -> None:
    days = pd.DatetimeIndex(["2026-03-02", "2026-03-09", "2026-03-10"])
    closes = pd.DataFrame({"SAP.XETRA": [1.0, 1.0, 1.0]}, index=days)
    fx = FxRates([("EUR", "USD", date(2026, 3, 2), 1.1)])
    out, missing = closes_in_base(closes, {"SAP.XETRA": "EUR"}, "USD", fx)
    assert out["SAP.XETRA"].notna().tolist() == [True, True, False]
    assert missing == []
    out, missing = closes_in_base(closes, {"SAP.XETRA": "CHF"}, "USD", fx)
    assert out["SAP.XETRA"].isna().all() and missing == ["CHF"]
