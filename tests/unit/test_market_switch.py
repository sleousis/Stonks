"""MarketSwitch: one yes or no about the market picks one of two sets
(REQ-LEAD-DRAW-1), and how much each name gets (REQ-LEAD-DRAW-3)."""

from __future__ import annotations

import copy
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.lab.catalog import strategy_catalog
from stonks.store.lake import DuckDBLake
from stonks.strategies._common import decision_interval
from stonks.strategies.base import strategy_data_tickers
from stonks.strategies.examples.market_switch import MarketSwitch

DATES = pd.bdate_range("2023-01-02", "2024-06-28")
N = len(DATES)
#: The market climbs to this bar, then falls to the end.
TOP = 250
#: The last bar of GONE.US, a market whose bars stop.
STOPS = 300

UP = DATES[TOP].to_pydatetime()
DOWN = DATES[N - 1].to_pydatetime()


def _swinging(size: float) -> np.ndarray:
    """A price that goes nowhere and moves by ``size`` a day."""
    return 100.0 * np.exp(size * (np.arange(N) % 2))


def _paths() -> dict[str, np.ndarray]:
    i = np.arange(N)
    market = 100.0 * np.exp(np.where(i <= TOP, 0.002 * i, 0.002 * TOP - 0.004 * (i - TOP)))
    return {
        "SPY.US": market,
        "QQQ.US": 100.0 * np.exp(0.001 * i),
        "MDY.US": 100.0 * np.exp(0.0005 * i),
        "IEF.US": np.full(N, 100.0),
        "CALM.US": _swinging(0.01),
        "WILD.US": _swinging(0.03),
        "GONE.US": market[: STOPS + 1],
    }


@pytest.fixture(scope="module")
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    for ticker, close in _paths().items():
        db.upsert_prices(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": DATES.date[: len(close)],
                    "open": close,
                    "high": close,
                    "low": close,
                    "close": close,
                    "adj_close": close,
                    "volume": 1e6,
                }
            )
        )
    yield db
    db.close()


def _switch(**params) -> MarketSwitch:
    return MarketSwitch(
        {"days": 50, "hold_when_yes": "SPY.US, QQQ.US", "hold_when_no": "IEF.US", **params}
    )


def _prices(*missing: str) -> dict[str, float]:
    return {t: 10.0 for t in _paths() if t not in missing}


def _decide(strategy, lake, as_of, portfolio, prices=None):
    prices = _prices() if prices is None else prices
    picks = [(s, t) for t in _paths() if (s := strategy.estimate_return(t, as_of, lake))]
    return {
        o.ticker: (o.side, pytest.approx(o.quantity))
        for o in strategy.decide(picks, portfolio, prices, as_of)
    }


# ---- the switch ----------------------------------------------------------------------


def test_it_is_in_the_catalogue_and_names_what_it_trades_and_reads():
    assert strategy_catalog()["market_switch"] is MarketSwitch
    assert _switch().traded_tickers() == ("SPY.US", "QQQ.US", "IEF.US")
    assert strategy_data_tickers(_switch(watch="GONE.US")) == ("GONE.US",)


def test_yes_holds_one_set_and_no_the_other(lake):
    assert _switch().read(UP, lake).side == "yes"
    assert _switch().read(UP, lake).shares == pytest.approx({"SPY.US": 0.5, "QQQ.US": 0.5})
    assert _switch().read(DOWN, lake).side == "no"
    assert _switch().read(DOWN, lake).shares == {"IEF.US": 1.0}


def test_the_first_answer_buys_its_set(lake):
    assert _decide(_switch(), lake, UP, Portfolio(cash=1000.0)) == {
        "SPY.US": ("buy", 50.0),
        "QQQ.US": ("buy", 50.0),
    }


def test_a_changed_answer_sells_the_other_set_and_buys_this_one(lake):
    book = Portfolio(cash=0.0, positions={"SPY.US": 60.0, "QQQ.US": 40.0})
    assert _decide(_switch(), lake, DOWN, book) == {
        "SPY.US": ("sell", 60.0),
        "QQQ.US": ("sell", 40.0),
        "IEF.US": ("buy", 100.0),
    }


def test_the_same_answer_trades_nothing_even_when_the_shares_drifted(lake):
    book = Portfolio(cash=0.0, positions={"SPY.US": 90.0, "QQQ.US": 10.0})
    assert _decide(_switch(), lake, UP, book) == {}


def test_a_name_of_the_set_that_got_its_price_late_is_bought_later(lake):
    first = _decide(_switch(), lake, UP, Portfolio(cash=1000.0), _prices("QQQ.US"))
    assert first == {"SPY.US": ("buy", 50.0)}  # the other half waits in cash
    book = Portfolio(cash=500.0, positions={"SPY.US": 50.0})
    assert _decide(_switch(), lake, UP, book) == {"QQQ.US": ("buy", 50.0)}


def test_a_name_that_cannot_be_bought_does_not_trim_the_others_every_day(lake):
    # QQQ.US costs more than its part, so an account of whole shares never gets it.
    book = Portfolio(cash=450.0, positions={"SPY.US": 55.0})
    assert _decide(_switch(), lake, UP, book) == {"QQQ.US": ("buy", 45.0)}


def test_a_set_inside_the_other_set_still_switches(lake):
    strategy = _switch(hold_when_no="SPY.US")
    book = Portfolio(cash=0.0, positions={"SPY.US": 100.0})
    assert _decide(strategy, lake, UP, book) == {
        "SPY.US": ("sell", 50.0),
        "QQQ.US": ("buy", 50.0),
    }


def test_a_no_sells_the_yes_set_even_when_the_other_set_has_no_price(lake):
    book = Portfolio(cash=0.0, positions={"SPY.US": 100.0})
    assert _decide(_switch(), lake, DOWN, book, _prices("IEF.US")) == {"SPY.US": ("sell", 100.0)}


# ---- no answer changes nothing -------------------------------------------------------


def test_too_little_history_changes_nothing(lake):
    early = DATES[20].to_pydatetime()
    book = Portfolio(cash=0.0, positions={"IEF.US": 100.0})
    strategy = _switch()
    assert strategy.read(early, lake).side is None
    assert _decide(strategy, lake, early, book) == {}
    assert _decide(_switch(), lake, early, Portfolio(cash=1000.0)) == {}


def test_a_market_whose_bars_stopped_changes_nothing(lake):
    strategy = _switch(watch="GONE.US")
    last = DATES[STOPS].to_pydatetime()
    assert strategy.read(last, lake).known
    later = DATES[STOPS + 20].to_pydatetime()
    assert not strategy.read(later, lake).known
    for book in (
        Portfolio(cash=0.0, positions={"SPY.US": 100.0}),
        Portfolio(cash=1000.0),
        Portfolio(cash=0.0, positions={"IEF.US": 100.0}),
    ):
        assert _decide(_switch(watch="GONE.US"), lake, later, book) == {}


def test_a_portfolio_that_sizes_by_score_still_sees_the_last_known_answer(lake):
    strategy = _switch(watch="GONE.US")
    later = DATES[STOPS + 20].to_pydatetime()
    assert strategy.read(later, lake).side == "no"
    assert strategy.estimate_return("IEF.US", later, lake) == 1.0
    assert strategy.estimate_return("SPY.US", later, lake) is None


def test_a_decision_without_a_reading_of_that_bar_does_nothing(lake):
    strategy = _switch()
    book = Portfolio(cash=0.0, positions={"IEF.US": 100.0})
    assert strategy.decide([], book, _prices(), UP) == []
    strategy.estimate_return("SPY.US", UP, lake)
    assert strategy.decide([], book, _prices(), DOWN) == []


def test_a_copy_made_between_reading_and_deciding_decides_the_same(lake):
    strategy = _switch()
    for ticker in _paths():
        strategy.estimate_return(ticker, UP.date(), lake)
    twin = copy.deepcopy(strategy, {id(lake): lake})
    book = Portfolio(cash=1000.0)
    ours = strategy.decide([], book, _prices(), UP.date())
    assert ours and [(o.ticker, o.side, o.quantity) for o in ours] == [
        (o.ticker, o.side, o.quantity) for o in twin.decide([], book, _prices(), UP.date())
    ]


# ---- the rhythm ----------------------------------------------------------------------


def test_a_quarterly_answer_holds_until_the_next_quarter_end(lake):
    strategy = _switch(rhythm="quarterly")
    # The daily answer has already turned to no by early March 2024.
    assert _switch().read(datetime(2024, 3, 20), lake).side == "no"
    assert strategy.read(datetime(2024, 3, 20), lake).side == "yes"  # asked on 29 December
    assert strategy.read(datetime(2024, 3, 28), lake).side == "no"  # the quarter's last session
    assert strategy.read(datetime(2024, 5, 2), lake).side == "no"


def test_an_intraday_decision_reads_the_quarter_end_whole(lake):
    strategy = _switch(rhythm="quarterly")
    with decision_interval(Interval.parse("1h")):
        assert strategy.read(datetime(2024, 4, 2, 15), lake).side == "no"
        # mid-session on the last day the quarter has not ended yet
        assert strategy.read(datetime(2024, 3, 28, 15), lake).side == "yes"


# ---- the question --------------------------------------------------------------------


def test_the_question_can_compare_two_names(lake):
    strategy = _switch(question="rose_more", watch="SPY.US", compare_with="QQQ.US", days=60)
    assert strategy_data_tickers(strategy) == ("SPY.US", "QQQ.US")
    assert strategy.read(UP, lake).side == "yes"
    assert strategy.read(DOWN, lake).side == "no"
    assert strategy.required_history_bars == 61


def test_a_question_can_bring_its_own_settings(lake):
    spec = {"kind": "price_trend", "ticker": "QQQ.US", "sma": 30}
    strategy = _switch(question=spec)
    assert strategy_data_tickers(strategy) == ("QQQ.US",)
    assert strategy.question.model_dump()["sma"] == 30
    assert strategy.read(DOWN, lake).side == "yes"


@pytest.mark.parametrize(
    ("params", "says"),
    [
        ({"question": "nope"}, "unknown regime condition"),
        ({"hold_when_yes": " , "}, "at least one name"),
        ({"hold_when_no": "QQQ.US, SPY.US"}, "same names"),
        ({"strongest": 3}, "strongest"),
    ],
)
def test_a_bad_setting_is_refused(params, says):
    with pytest.raises(ValueError, match=says):
        _switch(**params)


# ---- which names, and how much -------------------------------------------------------


def test_only_the_strongest_names_of_the_yes_set(lake):
    strategy = _switch(hold_when_yes="MDY.US, SPY.US, QQQ.US", strongest=1, strongest_days=90)
    assert strategy.read(UP, lake).shares == {"SPY.US": 1.0}
    two = _switch(hold_when_yes="MDY.US, SPY.US, QQQ.US", strongest=2, strongest_days=90)
    assert two.read(UP, lake).shares == pytest.approx({"SPY.US": 0.5, "QQQ.US": 0.5})


def test_a_missing_name_leaves_its_part_of_the_strongest_in_cash(lake):
    strategy = _switch(hold_when_yes="SPY.US, NONE.US", strongest=2)
    assert strategy.read(UP, lake).shares == {"SPY.US": 0.5}


def test_calmer_gives_less_money_to_the_name_that_swings_more(lake):
    strategy = _switch(hold_when_yes="WILD.US, CALM.US", how_much="calmer")
    shares = strategy.read(UP, lake).shares
    assert shares == pytest.approx({"CALM.US": 0.75, "WILD.US": 0.25})  # it swings 3 times more


def test_a_price_that_never_moves_has_no_volatility_and_gets_an_equal_part(lake):
    strategy = _switch(hold_when_yes="IEF.US, CALM.US", hold_when_no="QQQ.US", how_much="calmer")
    assert strategy.read(UP, lake).shares == pytest.approx({"IEF.US": 0.5, "CALM.US": 0.5})


@pytest.fixture
def sized(lake, monkeypatch):
    """Market values of 300, 100 and nothing, read at the asked day."""
    asked: list[object] = []
    caps = {"SPY.US": 300.0, "QQQ.US": 100.0, "MDY.US": None}

    def strategy(**params) -> MarketSwitch:
        made = _switch(how_much="bigger", **params)

        def metrics(ticker, as_of, lake, **_):
            asked.append(as_of)
            return {"market_cap": caps.get(ticker)}

        monkeypatch.setattr(made._figures, "metrics", metrics)
        return made

    return strategy, asked


def test_bigger_gives_more_money_to_bigger_companies(lake, sized):
    make, asked = sized
    assert make().read(UP, lake).shares == pytest.approx({"SPY.US": 0.75, "QQQ.US": 0.25})
    assert set(asked) == {UP}  # the size known at the decision, never a later one


def test_a_company_without_a_size_gets_an_equal_part(lake, sized):
    make, _ = sized
    shares = make(hold_when_yes="SPY.US, QQQ.US, MDY.US").read(UP, lake).shares
    assert shares == pytest.approx({"SPY.US": 0.5, "QQQ.US": 1 / 6, "MDY.US": 1 / 3})


def test_sizes_in_different_currencies_are_not_compared(lake, sized):
    make, asked = sized
    shares = make(hold_when_yes="SPY.US, SAP.XETRA").read(UP, lake).shares
    assert shares == pytest.approx({"SPY.US": 0.5, "SAP.XETRA": 0.5})
    assert asked == []


def test_a_date_reads_like_its_midnight(lake):
    assert _switch().read(date(2024, 6, 28), lake) == _switch().read(datetime(2024, 6, 28), lake)
