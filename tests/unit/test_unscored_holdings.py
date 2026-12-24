"""The construction pipeline holds what a strategy could not score.

``BookInput.unscored`` names it. The orders made from the signals never
reduce such a position, and everything else still acts on it."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.config import RiskPolicy
from stonks.core.types import Order, Portfolio
from stonks.portfolio.explain import explain
from stonks.portfolio.pipeline import BookInput, ConstructionSettings, MarketView, build_orders
from stonks.portfolio.unscored import still_held, unscored_holdings, without_closes
from stonks.production.rules import RiskContext
from stonks.strategies.soft_fail import ScoreFailure, TickerScorer, score_tickers

AS_OF = date(2026, 3, 20)
PRICES = {"X": 10.0, "Y": 20.0, "Z": 50.0, "H": 5.0}
BROKEN = ScoreFailure("ValueError: broken")


def on(*tickers: str) -> ScoreFailure:
    return ScoreFailure("ValueError: no data", frozenset(tickers))


class Rotates:
    """Sells what it did not pick and buys 10 of each pick."""

    supports_short = False

    def decide(self, my_picks, portfolio, prices, as_of):
        picked = {t for _, t in my_picks}
        orders = [
            Order(f"s:{t}", t, "sell" if q > 0 else "buy", abs(q))
            for t, q in portfolio.positions.items()
            if q and t not in picked
        ]
        return orders + [Order(f"b:{t}", t, "buy", 10.0) for t in sorted(picked)]


def decide(
    signals, positions, *, method="single_winner", owner=None, cash=1_000.0, vols=None, **book
):
    portfolio = Portfolio(cash=cash, positions=dict(positions))
    result = build_orders(
        signals,
        BookInput(portfolio=portfolio, construction=ConstructionSettings(method=method), **book),
        MarketView(as_of=AS_OF, prices=PRICES, vols_annual=vols or {}),
        strategies=lambda sid: Rotates(),
        exit_owner=lambda: owner,
    )
    return result, portfolio


def moves(result) -> list[tuple[str, str]]:
    return sorted((o.ticker, o.side) for o in result.orders)


OWNED = {"H": {"bad": 1.0}, "Y": {"good": 1.0}}
BOTH = pytest.mark.parametrize("method", ["single_winner", "equal_weight_top_n"])


@BOTH
def test_only_what_the_failed_strategy_owns_is_held(method):
    result, _ = decide(
        {"good": {"X": 0.1}},
        {"H": 10.0, "Y": 5.0},
        method=method,
        unscored={"bad": BROKEN},
        prior_attribution=OWNED,
    )
    assert moves(result) == [("X", "buy"), ("Y", "sell")]
    assert result.held_unscored == ["H"]


@BOTH
def test_a_held_name_that_failed_is_held_and_the_rest_goes_on(method):
    result, _ = decide(
        {"s": {"X": 0.1}},
        {"H": 10.0, "Y": 5.0},
        method=method,
        unscored={"s": on("H", "Z")},
        prior_attribution={"H": {"s": 1.0}, "Y": {"s": 1.0}},
    )
    assert moves(result) == [("X", "buy"), ("Y", "sell")]
    assert result.held_unscored == ["H"]  # Z failed too, and is not held


@BOTH
def test_a_position_nobody_is_known_to_own_is_held(method):
    result, _ = decide(
        {"good": {"X": 0.1}}, {"H": 10.0}, method=method, unscored={"bad": BROKEN}, cash=100.0
    )
    assert moves(result) == [("X", "buy")]


@pytest.mark.parametrize("cash", [0.0, 500.0])
def test_nothing_is_decided_when_the_owner_could_not_be_scored(cash):
    result, _ = decide({}, {"H": 10.0}, owner="bad", unscored={"bad": BROKEN}, cash=cash)
    assert (result.orders, result.reason, result.held_unscored) == ([], "not_scored", ["H"])


def test_an_empty_book_says_it_was_not_scored():
    result, _ = decide({}, {}, unscored={"bad": BROKEN})
    assert result.reason == "not_scored"
    assert decide({"good": {}}, {}, unscored={"good": on("X")})[0].reason == "no_candidates"
    targets, _ = decide({}, {"H": 1.0}, method="equal_weight_top_n", unscored={"bad": BROKEN})
    assert (targets.reason, targets.held_unscored) == ("not_scored", ["H"])


def test_a_strategy_outside_the_book_changes_nothing():
    result, _ = decide(
        {"good": {"X": 0.1}},
        {"H": 10.0},
        unscored={"bad": BROKEN},
        strategy_weights={"good": 1.0},
    )
    assert moves(result) == [("H", "sell"), ("X", "buy")]
    assert result.held_unscored == []


def test_an_exit_without_picks_keeps_the_names_it_could_not_score():
    result, _ = decide(
        {"s": {}},
        {"H": 10.0, "Y": 5.0},
        owner="s",
        unscored={"s": on("H")},
        prior_attribution={"H": {"s": 1.0}, "Y": {"s": 1.0}},
    )
    assert result.exit_only and moves(result) == [("Y", "sell")]


def test_buys_do_not_count_on_the_proceeds_of_a_held_position():
    """Half in cash, half in H: the new pick gets the cash, not the book."""
    result, _ = decide(
        {"good": {"X": 0.1}},
        {"H": 100.0},
        method="equal_weight_top_n",
        cash=500.0,
        unscored={"bad": BROKEN},
        prior_attribution=OWNED,
    )
    [buy] = result.orders
    assert buy.ticker == "X" and buy.quantity * PRICES["X"] <= 500.0


def test_the_failed_strategys_capital_does_not_move_to_the_others():
    book = {
        "method": "vol_target",
        "vols": {"X": 0.4},
        "strategy_weights": {"good": 0.5, "bad": 0.5},
    }
    calm, _ = decide({"good": {"X": 0.1}, "bad": {}}, {}, **book)
    failed, _ = decide({"good": {"X": 0.1}}, {}, unscored={"bad": BROKEN}, **book)
    alone, _ = decide({"good": {"X": 0.1}}, {}, **book)
    assert failed.target_book.weights == calm.target_book.weights
    assert failed.target_book.weights["X"] < alone.target_book.weights["X"]


def test_a_held_position_keeps_its_recorded_owners():
    """The scored co-owner still wants H, at less. The shares stay as they were,
    so tomorrow the failed strategy still protects its part."""
    result, _ = decide(
        {"good": {"H": 0.1, "X": 0.1, "Y": 0.1, "Z": 0.1}},
        {"H": 190.0},
        method="equal_weight_top_n",
        cash=50.0,
        unscored={"bad": BROKEN},
        prior_attribution={"H": {"bad": 0.5, "good": 0.5}},
    )
    assert "H" not in {o.ticker for o in result.orders if o.side == "sell"}
    assert "H" not in result.attribution and "X" in result.attribution


@BOTH
@pytest.mark.parametrize("signals", [{"good": {"X": 0.1}}, {}])
def test_risk_rules_still_sell_a_held_position(method, signals):
    """Also when no strategy at all could be scored."""
    policy = RiskPolicy(rules={"max_holding": {"max_holding_bars": 2}})
    days = pd.bdate_range(end=AS_OF, periods=5)
    portfolio = Portfolio(cash=1_000.0, positions={"H": 10.0})
    context = RiskContext(
        portfolio=portfolio,
        prices=PRICES,
        asset_classes={},
        policy=policy,
        as_of=AS_OF,
        history={"H": pd.DataFrame({"close": 5.0}, index=days)},
        entry_dates={"H": days[0].date()},
    )
    result, _ = decide(
        signals,
        {"H": 10.0},
        method=method,
        owner="bad",
        unscored={"bad": BROKEN},
        prior_attribution=OWNED,
        risk=policy,
        risk_context=context,
    )
    assert ("H", "sell") in moves(result)
    assert result.reason is None
    assert result.held_unscored == []  # sold, so nobody is told it was held


@pytest.mark.parametrize("scored_short", [True, False])
def test_a_short_that_could_not_be_scored_is_not_covered(scored_short):
    class Shorts(Rotates):
        supports_short = scored_short

    portfolio = Portfolio(cash=2_000.0, positions={"H": -20.0, "Y": -5.0})
    result = build_orders(
        {"good": {"X": 0.1}},
        BookInput(
            portfolio=portfolio,
            construction=ConstructionSettings(method="equal_weight_top_n"),
            unscored={"bad": BROKEN},
            prior_attribution=OWNED,
            allow_short=True,
        ),
        MarketView(as_of=AS_OF, prices=PRICES),
        strategies=lambda sid: Shorts(),
    )
    assert ("H", "buy") not in moves(result) and ("Y", "buy") in moves(result)


def test_the_run_says_why_it_was_held():
    signals = {"good": {"X": 0.1}}
    result, portfolio = decide(
        signals, {"H": 10.0, "Y": 5.0}, unscored={"bad": BROKEN}, prior_attribution=OWNED
    )
    by_ticker = {d.ticker: d for d in explain(signals, signals, result, portfolio, PRICES)}
    held = by_ticker["H"]
    assert (held.step, held.outcome) == ("unscored", "held")
    assert held.summary() == "H: could not be scored today, so it was held"
    assert by_ticker["Y"].step == "traded"


# ---- the shared rule ----------------------------------------------------------------


def test_an_owner_that_left_the_book_does_not_decide():
    portfolio = Portfolio(cash=0.0, positions={"H": 1.0, "Y": 0.0})
    gone = {"H": {"gone": 1.0}}
    assert unscored_holdings(portfolio, {"bad": BROKEN}, gone, ["good"]) == {"H"}
    owned = {"H": {"good": 1.0}}
    assert unscored_holdings(portfolio, {"bad": BROKEN}, owned, ["good"]) == frozenset()
    # the strategy that decides alone needs a score for what it sells
    alone = unscored_holdings(portfolio, {"good": on("H")}, owned, ["good"], decider="good")
    assert alone == {"H"}


def test_closes_are_dropped_and_adds_are_kept():
    orders = [
        Order("a", "H", "sell", 1.0),
        Order("b", "H", "buy", 1.0),
        Order("c", "Y", "buy", 1.0),
        Order("d", "Y", "sell", 1.0),
        Order("e", "X", "sell", 1.0),
    ]
    positions = {"H": 5.0, "Y": -5.0, "X": 1.0}
    kept = without_closes(orders, positions, {"H", "Y"})
    assert [o.client_id for o in kept] == ["b", "d", "e"]
    assert still_held({"H", "Y"}, kept, positions) == ["H", "Y"]
    assert still_held({"H", "Y"}, orders[:2], positions) == ["Y"]


class Fails:
    id = "fails"

    def __init__(self, on: set[str]) -> None:
        self.on = on

    def estimate_return(self, ticker, as_of, lake):
        if ticker in self.on:
            raise ValueError(f"no data for {ticker}")
        return 0.1


def test_a_pass_says_what_it_could_not_score():
    scorer = TickerScorer(Fails({"B"}))
    scores, failure = score_tickers(scorer, ["A", "B"], AS_OF, None)
    assert scores == {"A": 0.1}
    assert failure == ScoreFailure("ValueError: no data for B", frozenset({"B"}))
    assert not failure.whole and failure.covers("B") and not failure.covers("A")
    # the next pass starts clean
    assert score_tickers(scorer, ["A"], AS_OF, None) == ({"A": 0.1}, None)


def test_a_strategy_that_fails_on_every_ticker_failed_as_a_whole():
    _, failure = score_tickers(TickerScorer(Fails({"A", "B"})), ["A", "B"], AS_OF, None)
    assert failure is not None and not failure.whole  # another part may have scored
    assert failure.over(["A", "B"]).whole and not failure.over(["A", "B", "C"]).whole
    assert failure.over(["A", "B"]).covers("anything")


def test_the_parts_of_one_strategy_join_into_one_failure():
    assert ScoreFailure.join([], ["A"]) is None
    some = ScoreFailure.join([on("A"), on("B")], ["A", "B", "C"])
    assert some is not None and some.tickers == {"A", "B"}
    everything = ScoreFailure.join([on("A"), on("B")], ["A", "B"])
    assert everything is not None and everything.whole
    stopped = ScoreFailure.join([on("A"), BROKEN], ["A", "B", "C"])
    assert stopped is not None and stopped.whole
