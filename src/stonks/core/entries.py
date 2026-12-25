"""How each open position was bought: its average price and when it opened.

One rule for every book (paper, model, live, the backtest and the intraday
engine), so a stop counts from the same price wherever a strategy runs
(REQ-FLOW-BLOCK-18). It replays a book's fills, oldest first:

- a fill that opens a position sets its price and its day;
- one that adds to it averages the price over the shares and keeps the day,
  unless it dwarfs what was left (:data:`_LEFTOVER`): then it is a new buy;
- one that sells part of it changes neither;
- one that closes it forgets both, so the next buy starts afresh, and one
  that crosses zero opens the other side at its own price;
- a split divides the price by its ratio, so the price stays in the shares
  the market quotes now. A dividend changes nothing: this is the price paid;
- a fill booked without a price (a broker can report the shares first) leaves
  the position's price unknown. Zero is never what a share cost.

Fees are left out, because a stop compares prices. Times are naive UTC, like
the bars. The result travels to the strategy on ``Portfolio.entries``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime

from stonks.core.corporate_actions import Split

#: Below this share of the larger side a remainder is rounding, not a position.
_DUST = 1e-9

#: A buy this much larger than what is left opens a new position. A broker
#: pays the odd part of a share a split leaves in cash, so the fills can keep
#: half a share nobody holds: it must not lend a new buy its old day and high.
_LEFTOVER = 0.1


@dataclass(frozen=True)
class PositionEntry:
    """How a position a book holds was bought, in the shares and the money
    its current price is quoted in."""

    #: The average price paid, or ``None`` when the book's fills do not say.
    price: float | None = None
    #: When the position last opened from flat (naive UTC).
    opened_at: datetime | None = None
    #: One unit of the lake's price in the money of ``price``: 0.01 for a
    #: close stored in pence and a price in pounds, times any FX rate. A
    #: strategy that compares with the bars divides by it.
    unit: float = 1.0

    def converted(self, rate: float) -> PositionEntry:
        """This entry in another money, at one ``rate`` for its price and
        its bars, so a currency move alone never reaches a stop."""
        price = None if self.price is None else self.price * rate
        return replace(self, price=price, unit=self.unit * rate)


@dataclass(frozen=True)
class EntryFill:
    """One fill as the replay reads it."""

    ticker: str
    #: Signed: a buy is positive, a sell negative.
    quantity: float
    price: float
    #: When it filled (naive UTC, see :func:`naive_utc`).
    at: datetime
    #: A person's own order, not a strategy's.
    by_hand: bool = False


@dataclass
class _Lot:
    quantity: float
    price: float
    opened_at: datetime


class OpenLots:
    """The open positions of one book, fill by fill (see the module doc)."""

    def __init__(self) -> None:
        self._lots: dict[str, _Lot] = {}

    def fill(self, ticker: str, quantity: float, price: float, at: datetime) -> None:
        """Book one fill of ``quantity`` shares (signed)."""
        if quantity == 0:
            return
        if not price > 0:
            price = math.nan  # unknown, and so is any average with it
        lot = self._lots.get(ticker)
        if lot is None:
            self._lots[ticker] = _Lot(quantity, price, at)
            return
        after = lot.quantity + quantity
        if 0 < lot.quantity / quantity <= _LEFTOVER:
            self._lots[ticker] = _Lot(after, price, at)
        elif lot.quantity * quantity > 0:
            lot.price = (lot.price * lot.quantity + price * quantity) / after
            lot.quantity = after
        elif abs(after) <= _DUST * max(abs(lot.quantity), abs(quantity)):
            del self._lots[ticker]
        elif lot.quantity * after < 0:
            self._lots[ticker] = _Lot(after, price, at)
        else:
            lot.quantity = after

    def split(self, ticker: str, ratio: float, *, shares: bool = True) -> None:
        """Follow a split of ``ratio`` new shares per old one. ``shares`` is
        off for a book that keeps its share count over a split."""
        lot = self._lots.get(ticker)
        if lot is not None:
            lot.price /= ratio
            if shares:
                lot.quantity *= ratio

    def drop(self, ticker: str) -> None:
        """The position is gone without a fill (its name delisted)."""
        self._lots.pop(ticker, None)

    def closing(self, ticker: str, quantity: float) -> float:
        """The part of a fill of ``quantity`` that would close shares held
        here (signed like ``quantity``)."""
        lot = self._lots.get(ticker)
        if lot is None or lot.quantity * quantity >= 0:
            return 0.0
        part = min(abs(lot.quantity), abs(quantity))
        return part if quantity > 0 else -part

    def entries(
        self, positions: Mapping[str, float], units: Mapping[str, float] | None = None
    ) -> dict[str, PositionEntry]:
        """The entry of every open position in ``positions`` (signed shares).
        One these fills do not explain (no fill, the other side, or a fill
        with no price) has none: it is held, but nobody knows what it cost."""
        out: dict[str, PositionEntry] = {}
        for ticker, quantity in positions.items():
            if quantity == 0:
                continue
            unit = (units or {}).get(ticker, 1.0)
            lot = self._lots.get(ticker)
            out[ticker] = (
                PositionEntry(lot.price, lot.opened_at, unit)
                if lot is not None and lot.quantity * quantity > 0 and lot.price > 0
                else PositionEntry(unit=unit)
            )
        return out


def replay_fills(
    fills: Iterable[EntryFill], splits: Iterable[Split] = (), *, split_shares: bool = True
) -> OpenLots:
    """The open positions the strategies of a book bought, from its ``fills``
    (oldest first) and the ``splits`` its prices already show. A split
    applies before the first fill on or after its ex-date.

    What a person bought by hand is theirs (``production.ownership``), so it
    has a replay of its own. A fill first closes its own side's shares, then
    the other's: shares a person sells for a strategy are gone from it."""
    mine, by_hand = OpenLots(), OpenLots()
    waiting: dict[str, list[Split]] = {}
    for split in sorted(splits, key=lambda s: s.ex_date):
        waiting.setdefault(split.ticker, []).append(split)

    def follow(ticker: str, day: date | None) -> None:
        due = waiting.get(ticker)
        while due and (day is None or due[0].ex_date <= day):
            ratio = due.pop(0).ratio
            for lots in (mine, by_hand):
                lots.split(ticker, ratio, shares=split_shares)

    for f in fills:
        follow(f.ticker, f.at.date())
        own, other = (by_hand, mine) if f.by_hand else (mine, by_hand)
        rest = f.quantity - own.closing(f.ticker, f.quantity)
        crossing = other.closing(f.ticker, rest)
        own.fill(f.ticker, f.quantity - crossing, f.price, f.at)
        other.fill(f.ticker, crossing, f.price, f.at)
    for ticker in waiting:
        follow(ticker, None)
    return mine


def naive_utc(moment: datetime) -> datetime:
    """``moment`` as naive UTC, the clock the bars are stamped in."""
    if moment.tzinfo is None:
        return moment
    return moment.astimezone(UTC).replace(tzinfo=None)
