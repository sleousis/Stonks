"""Average cost per open position, replayed from the fill history.

Weighted-average method: a fill that opens or adds to a position folds its
price (plus its fee) into the average; a fill that reduces it realizes P&L
and leaves the average unchanged; a fill that crosses zero starts a new
basis at its own price. Closed positions have no cost. A split multiplies
the held quantity by its ratio and keeps the total cost, so the average
follows the shares the book holds after it.

Option prices are per share of the deliverable, so a fee counts per unit of
the contract's multiplier. An option that was assigned or exercised leaves
the book at its own average, and that premium goes into the price of the
shares it delivered: 100 shares put to you at 190 after a premium of 2.00
cost 188 each (REQ-ADV-OPTLIVE-19).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

_EPS = 1e-9


@dataclass(frozen=True)
class FillLot:
    ticker: str
    #: Signed: positive for buys, negative for sells.
    quantity: float
    price: float
    fee: float = 0.0
    #: The fill's day, so splits on or before it apply first.
    day: date | None = None
    #: Units per contract (1 for a stock, 100 for a standard option).
    multiplier: float = 1.0
    fill_id: int | None = None
    #: The fill that took an assigned or exercised option off the book: the
    #: ``fill_id`` of the stock fill it settled into.
    settles_into: int | None = None


@dataclass(frozen=True)
class SplitEvent:
    ticker: str
    ex_date: date
    #: New shares per old share.
    ratio: float


def average_costs(fills: Iterable[FillLot], splits: Iterable[SplitEvent] = ()) -> dict[str, float]:
    """``{ticker: average cost per share}`` for every still-open position,
    replaying ``fills`` in the order given (oldest first). Each of
    ``splits`` (the ones applied to the book) scales the held quantity
    before the first fill on or after its ex-date, else at the end."""
    qty: dict[str, float] = {}
    basis: dict[str, float] = {}  # signed total cost of the open quantity
    due: dict[str, list[SplitEvent]] = {}
    for sp in sorted(splits, key=lambda x: x.ex_date):
        if sp.ratio > 0:
            due.setdefault(sp.ticker, []).append(sp)

    def split_until(ticker: str, day: date | None) -> None:
        waiting = due.get(ticker)
        while waiting and (day is None or waiting[0].ex_date <= day):
            qty[ticker] = qty.get(ticker, 0.0) * waiting.pop(0).ratio

    #: Net premium paid (received: negative) per stock fill it went into.
    premium: dict[int, float] = {}
    for f in fills:
        if f.day is not None:
            split_until(f.ticker, f.day)
        held = qty.get(f.ticker, 0.0)
        new = held + f.quantity
        fee = f.fee / f.multiplier
        if f.settles_into is not None:
            closes = -f.quantity if held * f.quantity < 0 else 0.0
            closes = min(abs(closes), abs(held)) * (1 if held > 0 else -1)
            released = basis.get(f.ticker, 0.0) * (closes / held) if closes else 0.0
            premium[f.settles_into] = (
                premium.get(f.settles_into, 0.0) + released * f.multiplier + f.fee
            )
            qty[f.ticker] = held - closes
            basis[f.ticker] = basis.get(f.ticker, 0.0) - released
            continue
        price = f.price
        if f.fill_id is not None and f.quantity:
            # a buy pays the premium on top, a sale gives it up: both are
            # ``paid / signed quantity``
            price += premium.pop(f.fill_id, 0.0) / f.quantity
        if abs(held) < _EPS or held * f.quantity > 0:
            # Opening or adding: fees make longs dearer and shorts cheaper.
            basis[f.ticker] = basis.get(f.ticker, 0.0) + f.quantity * price + fee
        elif abs(new) < _EPS:
            basis[f.ticker] = 0.0
        elif held * new < 0:
            # Crossed zero: the remainder is a fresh position at this price.
            basis[f.ticker] = new * price
        else:
            basis[f.ticker] = basis[f.ticker] * (new / held)
        qty[f.ticker] = new
    for ticker in list(due):
        split_until(ticker, None)
    return {t: basis[t] / q for t, q in qty.items() if abs(q) >= _EPS}
