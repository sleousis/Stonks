"""FixedMix: a typed share per name, traded back to on a rhythm or past a
drift limit (REQ-LEAD-DRAW-2)."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from stonks.core.types import Portfolio
from stonks.lab.catalog import strategy_catalog
from stonks.portfolio.mix import FixedMix as MixTarget
from stonks.strategies.base import strategy_metadata
from stonks.strategies.examples.fixed_mix import FixedMix

MID_QUARTER = datetime(2024, 5, 14)
QUARTER_END = datetime(2024, 6, 28)
FLAT = {"SPY.US": 10.0, "AGG.US": 10.0, "XLE.US": 10.0}


def _orders(strategy, portfolio, prices, as_of=MID_QUARTER):
    picks = [(w, t) for t in prices if (w := strategy.estimate_return(t, as_of, None))]
    return {
        o.ticker: (o.side, pytest.approx(o.quantity))
        for o in strategy.decide(picks, portfolio, prices, as_of)
    }


def _mix(**params) -> FixedMix:
    return FixedMix({"mix": "SPY.US 60%, AGG.US 40%", **params})


def test_it_is_in_the_catalogue_as_a_benchmark():
    assert strategy_catalog()["fixed_mix"] is FixedMix
    assert strategy_metadata(FixedMix).alpha_family == "benchmark"
    assert _mix().traded_tickers() == ("SPY.US", "AGG.US")


def test_the_target_is_the_object_a_plan_spends_money_toward():
    assert _mix().mix == MixTarget.parse({"SPY.US": 0.6, "AGG.US": 0.4})


def test_the_first_decision_buys_the_mix_and_leaves_the_rest_in_cash():
    strategy = _mix(mix="SPY.US 60%, AGG.US 30%")
    assert _orders(strategy, Portfolio(cash=1000.0), FLAT) == {
        "SPY.US": ("buy", 60.0),
        "AGG.US": ("buy", 30.0),
    }


def test_between_the_dates_a_drifted_book_is_left_alone():
    book = Portfolio(cash=0.0, positions={"SPY.US": 80.0, "AGG.US": 20.0})
    assert _orders(_mix(), book, FLAT) == {}


def test_the_last_session_of_the_quarter_trades_back_to_the_mix():
    book = Portfolio(cash=0.0, positions={"SPY.US": 80.0, "AGG.US": 20.0})
    assert _orders(_mix(), book, FLAT, QUARTER_END) == {
        "SPY.US": ("sell", 20.0),
        "AGG.US": ("buy", 20.0),
    }
    assert _orders(_mix(rhythm="never"), book, FLAT, QUARTER_END) == {}


def test_a_name_past_the_drift_limit_trades_the_book_back_on_any_day():
    book = Portfolio(cash=0.0, positions={"SPY.US": 66.0, "AGG.US": 34.0})
    assert _orders(_mix(rhythm="never", drift_limit=0.05), book, FLAT) == {
        "SPY.US": ("sell", 6.0),
        "AGG.US": ("buy", 6.0),
    }
    assert _orders(_mix(rhythm="never", drift_limit=0.07), book, FLAT) == {}


def test_a_name_outside_the_mix_is_sold_when_the_book_is_traded_back():
    book = Portfolio(cash=0.0, positions={"SPY.US": 60.0, "XLE.US": 40.0})
    assert _orders(_mix(), book, FLAT, QUARTER_END) == {
        "XLE.US": ("sell", 40.0),
        "AGG.US": ("buy", 40.0),
    }


def test_a_name_without_a_price_keeps_its_share_in_cash():
    prices = {"SPY.US": 10.0}
    assert _orders(_mix(), Portfolio(cash=1000.0), prices) == {"SPY.US": ("buy", 60.0)}


def test_a_name_that_gets_its_price_late_is_bought_then_and_nothing_else_trades():
    strategy = _mix(rhythm="never")
    book = Portfolio(cash=400.0, positions={"SPY.US": 60.0})
    assert _orders(strategy, book, FLAT) == {"AGG.US": ("buy", 40.0)}
    drifted = Portfolio(cash=300.0, positions={"SPY.US": 70.0})
    assert _orders(strategy, drifted, FLAT) == {"AGG.US": ("buy", 30.0)}  # all the cash there is


def test_nothing_trades_while_a_held_name_has_no_price():
    book = Portfolio(cash=0.0, positions={"SPY.US": 80.0, "AGG.US": 20.0})
    assert _orders(_mix(drift_limit=0.05), book, {"SPY.US": 10.0}, QUARTER_END) == {}


def test_a_date_and_a_datetime_decide_the_same():
    book = Portfolio(cash=0.0, positions={"SPY.US": 80.0, "AGG.US": 20.0})
    assert _orders(_mix(), book, FLAT, date(2024, 6, 28)) == _orders(
        _mix(), book, FLAT, QUARTER_END
    )


def test_a_mix_over_100_percent_is_refused():
    with pytest.raises(ValueError, match="more than 100%"):
        FixedMix({"mix": "SPY.US 80%, AGG.US 40%"})
    with pytest.raises(ValueError):
        _mix(rhythm="hourly")
