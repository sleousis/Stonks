"""An order against a broker's order book (REQ-LEAD-TICK-5): the spread, the
cost through the levels, and a book that is never old or crossed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.core.clock import FakeClock
from stonks.execution.brokers.base import BookLevel, OrderBook
from stonks.execution.depth import fill_cost, read_book, usable_book

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)


def _book(
    bids: list[tuple[float, float]] | None = None,
    asks: list[tuple[float, float]] | None = None,
    age: float = 0.0,
) -> OrderBook:
    return OrderBook(
        "A.US",
        bids=tuple(BookLevel(p, s) for p, s in bids or [(99.9, 100.0), (99.8, 100.0)]),
        asks=tuple(BookLevel(p, s) for p, s in asks or [(100.1, 100.0), (100.3, 100.0)]),
        as_of=NOW - timedelta(seconds=age),
    )


def test_an_order_inside_the_first_level_pays_half_the_spread() -> None:
    cost = fill_cost(_book(), "buy", 40)
    assert cost is not None
    assert cost.spread == pytest.approx(0.2)
    assert cost.spread_bps == pytest.approx(20.0)
    assert (cost.levels, cost.average_price, cost.beyond) == (1, 100.1, 0.0)
    assert cost.cost == pytest.approx(0.1 * 40)
    assert cost.cost_bps == pytest.approx(10.0)


def test_a_larger_order_goes_through_the_levels() -> None:
    cost = fill_cost(_book(), "buy", 150)
    assert cost is not None
    assert cost.average_price == pytest.approx((100 * 100.1 + 50 * 100.3) / 150)
    assert (cost.levels, cost.worst_price, cost.quantity) == (2, 100.3, 150)


def test_what_the_levels_cannot_fill_is_said() -> None:
    cost = fill_cost(_book(), "sell", 500)
    assert cost is not None
    assert (cost.quantity, cost.beyond) == (200, 300)
    assert cost.average_price == pytest.approx(99.85)


def test_a_limit_takes_only_the_levels_within_it() -> None:
    cost = fill_cost(_book(), "buy", 150, limit=100.1)
    assert cost is not None
    assert (cost.quantity, cost.beyond, cost.worst_price) == (100, 50, 100.1)
    assert fill_cost(_book(), "buy", 150, limit=100.0) is None
    assert fill_cost(_book(), "sell", 10, limit=100.0) is None


@pytest.mark.parametrize(
    ("book", "usable"),
    [
        (_book(), True),
        (_book(age=5.0), True),
        (_book(age=5.1), False),
        (_book(age=-5.1), False),  # a clock that runs ahead says nothing either
        (_book(bids=[(100.2, 1.0)]), False),
        (_book(bids=[(100.1, 1.0)]), True),  # locked, not crossed
        (OrderBook("A.US", (), (BookLevel(1.0, 1.0),), NOW), False),
        (OrderBook("A.US", (BookLevel(1.0, 1.0),), (), NOW), False),
        (None, False),
    ],
)
def test_only_a_whole_fresh_book_is_used(book: OrderBook | None, usable: bool) -> None:
    assert usable_book(book, NOW) is usable


class _Broker:
    def __init__(self, book: OrderBook | Exception) -> None:
        self.book = book

    def depth(self, tickers: list[str]) -> dict[str, OrderBook]:
        if isinstance(self.book, Exception):
            raise self.book
        return {"A.US": self.book}


def test_reading_a_book_never_raises() -> None:
    clock = FakeClock(NOW)
    assert read_book(_Broker(_book()), "A.US", clock) == _book()
    assert read_book(_Broker(_book(age=9)), "A.US", clock) is None
    assert read_book(_Broker(RuntimeError("down")), "A.US", clock) is None
    assert read_book(_Broker(_book()), "B.US", clock) is None
    assert read_book(object(), "A.US", clock) is None
