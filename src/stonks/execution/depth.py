"""What an order costs to fill through the broker's order book
(REQ-LEAD-TICK-5).

:func:`read_book` asks a broker for the book of one ticker and keeps it only
when it says something about now: both sides filled, not crossed, at most
:data:`MAX_BOOK_AGE` old. :func:`fill_cost` then walks the side the order
would take, level by level, up to :data:`~stonks.execution.brokers.base
.MAX_DEPTH_LEVELS` levels.

Anything else (no market depth in the login, an old or crossed book, a broker
that does not answer) gives ``None``, and the ticket keeps its normal cost
line. A book is only read for an order somebody is looking at. It never feeds
a strategy and is never stored.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.types import OrderSide
from stonks.execution.brokers.base import BookLevel, DepthSource, OrderBook
from stonks.logging import get_logger

_log = get_logger("stonks.execution.depth")

#: A book older than this is never used.
MAX_BOOK_AGE = timedelta(seconds=5)
_DUST = 1e-9


@dataclass(frozen=True)
class FillCost:
    """Filling an order against the book as it stands now."""

    bid: float
    ask: float
    #: What the levels that are shown can fill of the order.
    quantity: float
    #: What is left of the order after the last level that is shown.
    beyond: float
    #: The price the filled part pays on average, and the last level's price.
    average_price: float
    worst_price: float
    #: Levels taken.
    levels: int
    as_of: datetime

    @property
    def spread(self) -> float:
        return self.ask - self.bid

    @property
    def spread_bps(self) -> float:
        return self.spread / self.middle * 10_000.0

    @property
    def middle(self) -> float:
        return (self.bid + self.ask) / 2.0

    @property
    def cost(self) -> float:
        """What the filled part pays over the middle of the spread, in the
        instrument's own currency."""
        return abs(self.average_price - self.middle) * self.quantity

    @property
    def cost_bps(self) -> float:
        return abs(self.average_price - self.middle) / self.middle * 10_000.0


def usable_book(book: OrderBook | None, now: datetime) -> bool:
    """Whether ``book`` says what an order would meet at ``now``."""
    if book is None or not book.bids or not book.asks:
        return False
    if book.bids[0].price > book.asks[0].price:  # crossed
        return False
    return -MAX_BOOK_AGE <= now - book.as_of <= MAX_BOOK_AGE


def fill_cost(
    book: OrderBook, side: OrderSide, quantity: float, limit: float | None = None
) -> FillCost | None:
    """``quantity`` against ``book``, a limit order only through levels
    within its ``limit``. ``None`` when no level is."""
    levels: Sequence[BookLevel] = book.asks if side == "buy" else book.bids
    left, paid, taken, worst = quantity, 0.0, 0, 0.0
    for level in levels:
        if limit is not None and (level.price > limit if side == "buy" else level.price < limit):
            break
        part = min(left, level.size)
        left -= part
        paid += part * level.price
        worst = level.price
        taken += 1
        if left <= _DUST * quantity:
            left = 0.0
            break
    filled = quantity - left
    if taken == 0 or filled <= 0:
        return None
    return FillCost(
        bid=book.bids[0].price,
        ask=book.asks[0].price,
        quantity=filled,
        beyond=left,
        average_price=paid / filled,
        worst_price=worst,
        levels=taken,
        as_of=book.as_of,
    )


def read_book(broker: object, ticker: str, clock: Clock = SYSTEM_CLOCK) -> OrderBook | None:
    """The broker's book of ``ticker``, or ``None`` when there is none to
    use. Never raises: the order ticket stands without it."""
    if not isinstance(broker, DepthSource):
        return None
    try:
        book = broker.depth([ticker]).get(ticker)
    except Exception as exc:
        _log.warning("depth.not_read", ticker=ticker, error=str(exc))
        return None
    if not usable_book(book, clock.now()):
        if book is not None:
            _log.info("depth.not_used", ticker=ticker, as_of=book.as_of.isoformat())
        return None
    return book
