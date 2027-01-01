"""The sizing seam: one portfolio is asked at a time, and no answer can
loosen a limit (REQ-FLOW-BLOCK-8, -9, REQ-FLOW-TEST-4)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import pytest

from stonks.config import RiskPolicy
from stonks.core.sizes import (
    BookTerms,
    Enter,
    Exit,
    Keep,
    SizeAnswer,
    SizeAsk,
    SizesRefused,
    book_terms,
    decide_for_book,
    orders_of,
)
from stonks.core.types import Order, Portfolio
from stonks.portfolio.pipeline import BookInput, MarketView, build_orders
from stonks.portfolio.settings import ConstructionSettings

AT = datetime(2026, 5, 4)
PRICES = {"A.US": 10.0, "B.US": 20.0, "C.US": 50.0}


class Fixed:
    """A strategy that gives the same answers whatever it is asked."""

    id = "fixed"
    supports_short = True

    def __init__(self, answers: Mapping[str, SizeAnswer]) -> None:
        self.answers = answers
        self.asked: list[BookTerms] = []

    def decide(self, picks: Any, portfolio: Portfolio, prices: Any, as_of: Any) -> list[Order]:
        terms = book_terms()
        self.asked.append(terms)
        ask = SizeAsk(picks, portfolio, prices, as_of, terms.may_short)
        return orders_of(self.answers, ask, strategy_id=self.id)


def _orders(
    answers: Mapping[str, SizeAnswer],
    portfolio: Portfolio | None = None,
    *,
    may_short: bool = False,
) -> list[Order]:
    book = portfolio or Portfolio(cash=1000.0)
    return orders_of(answers, SizeAsk([], book, PRICES, AT, may_short), strategy_id="s")


# ---- answers become orders -----------------------------------------------------


def test_enter_buys_the_weight_and_exit_sells_the_whole_position():
    book = Portfolio(cash=500.0, positions={"B.US": 25.0})  # worth 1000 in all
    out = _orders({"B.US": Exit(), "A.US": Enter(0.3)}, book)
    assert [(o.side, o.ticker, o.quantity) for o in out] == [
        ("sell", "B.US", 25.0),
        ("buy", "A.US", pytest.approx(30.0)),
    ]


def test_a_held_name_that_is_kept_or_not_answered_gets_no_order():
    book = Portfolio(cash=0.0, positions={"A.US": 1.0, "B.US": 1.0})
    assert _orders({"A.US": Keep()}, book) == []


def test_buys_spend_only_the_cash_on_hand_and_never_a_sale_to_come():
    book = Portfolio(cash=100.0, positions={"B.US": 45.0})
    out = _orders({"B.US": Exit(), "A.US": Enter(0.5), "C.US": Enter(0.4)}, book)
    assert [(o.ticker, o.quantity) for o in out if o.side == "buy"] == [("A.US", 10.0)]


def test_a_stop_says_so_in_the_order():
    book = Portfolio(cash=0.0, positions={"A.US": 1.0})
    (order,) = _orders({"A.US": Exit(price_stop=True)}, book)
    assert order.decision_context == {"price_exit": True}


def test_a_short_opens_and_closes_only_where_both_allow_it():
    (opened,) = _orders({"A.US": Enter(-0.5)}, may_short=True)
    assert (opened.side, opened.position_effect, opened.quantity) == ("sell", "open", 50.0)
    book = Portfolio(cash=1500.0, positions={"A.US": -50.0})
    (closed,) = _orders({"A.US": Exit()}, book)
    assert (closed.side, closed.position_effect, closed.quantity) == ("buy", "close", 50.0)


# ---- what is refused (REQ-FLOW-TEST-4) -------------------------------------------

REFUSED: dict[str, Mapping[str, SizeAnswer]] = {
    "not a number": {"A.US": Enter(math.nan)},
    "endless": {"A.US": Enter(math.inf)},
    "endless short": {"A.US": Enter(-math.inf)},
    "nothing": {"A.US": Enter(0.0)},
    "text": {"A.US": Enter("0.5")},  # type: ignore[arg-type]
    "yes": {"A.US": Enter(True)},
    "one stock over 100%": {"A.US": Enter(1.01)},
    "all names over 100%": {"A.US": Enter(0.6), "B.US": Enter(0.5)},
    "short without permission": {"A.US": Enter(-0.1)},
    "one bad among good": {"A.US": Enter(0.1), "B.US": Enter(math.nan)},
}


@pytest.mark.parametrize("name", REFUSED)
def test_bad_sizes_are_refused_before_any_order(name: str):
    with pytest.raises(SizesRefused, match="were refused"):
        _orders(REFUSED[name])


@pytest.mark.parametrize("name", [n for n in REFUSED if n != "short without permission"])
def test_leave_to_short_lets_no_other_bad_size_through(name: str):
    with pytest.raises(SizesRefused):
        _orders(REFUSED[name], may_short=True)


def test_shorts_count_toward_the_100_percent():
    with pytest.raises(SizesRefused, match="100%"):
        _orders({"A.US": Enter(0.6), "B.US": Enter(-0.6)}, may_short=True)


def test_what_is_kept_counts_and_what_is_sold_does_not():
    book = Portfolio(cash=500.0, positions={"B.US": 25.0})
    with pytest.raises(SizesRefused, match="100%"):
        _orders({"A.US": Enter(0.6)}, book)
    assert _orders({"B.US": Exit(), "A.US": Enter(0.6)}, book)


def test_a_held_name_cannot_be_entered_again():
    with pytest.raises(SizesRefused, match="held already"):
        _orders({"A.US": Enter(0.1)}, Portfolio(cash=500.0, positions={"A.US": 1.0}))


# ---- one portfolio at a time (REQ-FLOW-BLOCK-9) ------------------------------------


def _book(**parts: Any) -> BookInput:
    return BookInput(
        portfolio=parts.pop("portfolio", Portfolio(cash=1000.0)),
        construction=ConstructionSettings(method="single_winner"),
        **parts,
    )


def _build(strategy: Any, book: BookInput, signals: Any = None):
    return build_orders(
        signals if signals is not None else {"fixed": {"A.US": 0.01}},
        book,
        MarketView(as_of=AT, prices=PRICES),
        strategies=lambda _sid: strategy,
    )


@pytest.mark.parametrize(
    ("weights", "signals", "alone"),
    [
        (None, {"fixed": {"A.US": 0.01}}, True),
        (None, {"fixed": {"A.US": 0.01}, "other": {}}, False),
        ({"fixed": 1.0}, {"fixed": {"A.US": 0.01}, "other": {}}, True),
        ({"fixed": 1.0, "off": 0.0}, {"fixed": {"A.US": 0.01}}, True),
        # a second strategy with nothing to say today is still followed
        ({"fixed": 1.0, "quiet": 1.0}, {"fixed": {"A.US": 0.01}}, False),
    ],
)
def test_a_strategy_hears_whether_the_portfolio_follows_it_alone(weights, signals, alone):
    strategy = Fixed({"A.US": Enter(0.2)})
    _build(strategy, _book(strategy_weights=weights), signals)
    assert [t.alone for t in strategy.asked] == [alone]


def test_the_terms_end_with_the_question():
    strategy = Fixed({})
    decide_for_book(strategy, [], Portfolio(cash=1.0), PRICES, AT, alone=False, may_short=True)
    assert strategy.asked == [BookTerms(alone=False, may_short=True)]
    assert book_terms() == BookTerms(alone=True, may_short=False)


def test_both_the_book_and_the_strategy_must_allow_a_short():
    pair = {"A.US": Enter(0.5), "B.US": Enter(-0.5, partner="A.US")}
    with pytest.raises(SizesRefused, match="short"):
        _build(Fixed(pair), _book())
    strategy = Fixed(pair)
    strategy.supports_short = False
    with pytest.raises(SizesRefused, match="short"):
        _build(strategy, _book(allow_short=True))
    sides = {o.ticker: o.side for o in _build(Fixed(pair), _book(allow_short=True)).orders}
    assert sides == {"A.US": "buy", "B.US": "sell"}


def test_a_short_leg_never_goes_without_its_bought_leg():
    pair = {"A.US": Enter(0.5), "B.US": Enter(-0.5, partner="A.US")}
    result = build_orders(
        {"fixed": {"A.US": 0.01}},
        _book(allow_short=True),
        MarketView(as_of=AT, prices=PRICES, buyable={"B.US"}),  # no fresh price for A
        strategies=lambda _sid: Fixed(pair),
    )
    assert result.stale_buys == ["A.US"]
    assert result.orders == []


def test_the_limits_still_cut_sizes_the_strategy_asked_for():
    result = _build(Fixed({"A.US": Enter(1.0)}), _book(risk=RiskPolicy(max_weight_per_ticker=0.1)))
    assert sum(o.quantity * PRICES[o.ticker] for o in result.orders) <= 100.0 + 1e-6
    assert result.adjustments
