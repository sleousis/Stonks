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
from stonks.strategies.soft_fail import (
    PRICE_EXIT,
    ScoreFailure,
    TickerScorer,
    score_tickers,
)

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


def test_a_failed_strategys_later_buy_does_not_keep_the_others_from_selling():
    """Nothing is picked, and the strategy behind the latest fill failed. The
    other one still decides on what it owns."""
    result, _ = decide(
        {"good": {}},
        {"H": 10.0, "Y": 5.0},
        owner="bad",
        unscored={"bad": BROKEN},
        prior_attribution=OWNED,
    )
    assert result.exit_only and result.decided_by == "good"
    assert moves(result) == [("Y", "sell")]
    assert result.held_unscored == ["H"]


# ---- the room the others have ---------------------------------------------------------

LONGS = {s: [f"{s}L{i}" for i in range(5)] for s in "ab"}
SHORTS = {s: [f"{s}S{i}" for i in range(5)] for s in "ab"}
FLAT_PRICES = {t: 10.0 for s in "ab" for t in (*LONGS[s], *SHORTS[s])}
OWNERS = {t: {t[0]: 1.0} for t in FLAT_PRICES}


class LongShort:
    supports_short = True

    def decide(self, my_picks, portfolio, prices, as_of):
        """A tenth of the book in every pick, and nothing else."""
        equity = portfolio.total_value(prices)
        held = portfolio.positions
        picked = {t: r for r, t in my_picks}
        orders = [
            Order(f"x:{t}", t, "sell" if q > 0 else "buy", abs(q))
            for t, q in held.items()
            if t not in picked
        ]
        return orders + [
            Order(f"n:{t}", t, "buy" if r > 0 else "sell", 0.1 * equity / prices[t])
            for t, r in picked.items()
            if t not in held
        ]


def scores(longs, shorts=()):
    return {
        **{t: 0.1 + i / 100 for i, t in enumerate(longs)},
        **{t: -0.1 - i / 100 for i, t in enumerate(shorts)},
    }


def rebalance(signals, positions, *, cash, method="equal_weight_top_n", params=None, **book):
    book.setdefault("allow_short", True)
    book.setdefault("strategy_weights", {"a": 0.5, "b": 0.5})
    portfolio = Portfolio(cash=cash, positions=dict(positions))
    result = build_orders(
        signals,
        BookInput(
            portfolio=portfolio,
            construction=ConstructionSettings(method=method, params=params or {}),
            prior_attribution=OWNERS,
            **book,
        ),
        MarketView(as_of=AS_OF, prices=FLAT_PRICES, vols_annual=dict.fromkeys(FLAT_PRICES, 0.2)),
        strategies=lambda sid: LongShort(),
        exit_owner=lambda: "a",
    )
    after = dict(positions)
    for order in result.orders:
        signed = order.quantity if order.side == "buy" else -order.quantity
        after[order.ticker] = after.get(order.ticker, 0.0) + signed
    return result, {t: q * 10.0 / portfolio.total_value(FLAT_PRICES) for t, q in after.items()}


def gross(weights, strategy=None) -> float:
    return sum(abs(w) for t, w in weights.items() if strategy in (None, t[0]))


def even(per_name, *names) -> dict[str, float]:
    """``per_name`` of a book of 10,000 long in each "L" name and short in each "S" one."""
    return {t: (1 if t[1] == "L" else -1) * per_name * 1_000.0 for t in names}


HEDGED = even(0.045, *FLAT_PRICES)  # both strategies hold five longs and five shorts


def test_a_failed_strategys_part_is_not_added_to_the_others():
    result, after = rebalance(
        {"a": scores(LONGS["a"], SHORTS["a"])}, HEDGED, cash=10_000.0, unscored={"b": BROKEN}
    )
    assert gross(after) <= 1.0 + 1e-9
    assert gross(after, "b") == pytest.approx(0.45)
    assert gross(after, "a") <= 0.5 + 1e-9  # its own half
    assert all(o.ticker[0] == "a" for o in result.orders)


def test_names_that_failed_do_not_make_room_for_the_rest():
    """One strategy that raises on half of its names."""
    _, after = rebalance(
        {"a": scores(LONGS["a"], SHORTS["a"])},
        HEDGED,
        cash=10_000.0,
        strategy_weights=None,
        unscored={"a": on(*LONGS["b"], *SHORTS["b"])},
    )
    assert gross(after) <= 1.0 + 1e-9


def test_the_strategy_that_decides_alone_counts_what_is_held_for_another():
    """The other strategy fills the book. The winner sells short, which needs
    no cash, so only this rule keeps it out."""
    result, after = rebalance(
        {"a": scores(LONGS["a"], SHORTS["a"])},
        even(0.1, *LONGS["b"], *SHORTS["b"]),
        cash=10_000.0,
        method="single_winner",
        unscored={"b": BROKEN},
    )
    assert result.decided_by == "a"
    assert gross(after) == pytest.approx(1.0)
    # with half of the book free it uses that half
    _, after = rebalance(
        {"a": scores(LONGS["a"], SHORTS["a"])},
        even(0.05, *LONGS["b"], *SHORTS["b"]),
        cash=10_000.0,
        method="single_winner",
        unscored={"b": BROKEN},
    )
    assert (gross(after, "a"), gross(after, "b")) == pytest.approx((0.5, 0.5))


def test_a_book_kept_partly_in_cash_stays_so():
    """At most half invested, long only: the cash is there, the room is not."""
    _, after = rebalance(
        {"a": scores(LONGS["a"])},
        even(0.05, *LONGS["a"], *LONGS["b"]),
        cash=5_000.0,
        params={"max_gross": 0.5},
        allow_short=False,
        unscored={"b": BROKEN},
    )
    assert gross(after) <= 0.5 + 1e-9


def test_a_failure_sells_nothing_of_the_others():
    """The failed strategy holds little. The other one has more than its half
    and keeps it, and what it sells it may put into its next pick."""
    held = {**even(0.18, *LONGS["a"]), **even(0.05, "bL0")}
    _, after = rebalance(
        {"a": scores([*LONGS["a"][1:], "aS0"])},
        held,
        cash=500.0,
        allow_short=False,
        unscored={"b": BROKEN},
    )
    assert after["aL0"] == 0.0 and after["bL0"] == pytest.approx(0.05)
    assert all(after[t] >= 0.18 - 1e-9 for t in LONGS["a"][1:])
    assert gross(after, "a") == pytest.approx(0.9, abs=0.02)


def test_the_part_of_a_failed_strategy_waits_in_cash():
    _, after = rebalance(
        {"a": scores(LONGS["a"])}, {}, cash=10_000.0, allow_short=False, unscored={"b": BROKEN}
    )
    assert gross(after) == pytest.approx(0.5)


def test_what_is_held_counts_toward_the_net_limits():
    """The failed strategy is net long up to the limit, so the other one may
    add a long only with a short of the same size."""
    _, after = rebalance(
        {"a": scores(LONGS["a"], ["aS0"])},
        even(0.04, *LONGS["b"]),
        cash=8_000.0,
        params={"max_net": 0.2},
        unscored={"b": BROKEN},
    )
    assert after["aS0"] < 0 < after["aL0"]
    assert sum(after.values()) <= 0.2 + 1e-9


def test_an_order_cut_for_what_is_held_says_so():
    result, _ = rebalance(
        {"a": scores(LONGS["a"], SHORTS["a"])},
        even(0.1, *LONGS["b"], *SHORTS["b"]),
        cash=10_000.0,
        method="single_winner",
        unscored={"b": BROKEN},
    )
    cuts = [a for a in result.adjustments if a.rule == "unscored"]
    assert {a.ticker for a in cuts} == {*LONGS["a"], *SHORTS["a"]}
    assert all(a.adjusted_quantity == 0.0 and "could not be scored" in a.reason for a in cuts)


def test_nothing_is_cut_when_every_strategy_was_scored():
    signals = {s: scores(LONGS[s], SHORTS[s]) for s in "ab"}
    result, after = rebalance(signals, {}, cash=10_000.0)
    assert gross(after) == pytest.approx(0.9)  # to the edge of the no-trade band
    assert result.adjustments == []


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


def test_a_strategys_own_stop_price_needs_no_score():
    portfolio = Portfolio(cash=0.0, positions={"H": 1.0, "Y": 1.0})
    owned = {"H": {"good": 1.0}, "Y": {"good": 1.0}}
    decided = [
        Order("a", "H", "sell", 1.0, decision_context=PRICE_EXIT),
        Order("b", "Y", "sell", 1.0),
    ]

    def kept(unscored):
        return unscored_holdings(portfolio, unscored, owned, ["good"], decided=decided)

    assert kept({"good": on("H", "Y")}) == {"Y"}
    # a strategy that could not run at all does not decide by its price either
    assert kept({"good": BROKEN}) == {"H", "Y"}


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
