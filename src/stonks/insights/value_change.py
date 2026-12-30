"""Why a portfolio's value changed between two snapshots (REQ-PORT-PNL-22).
Pure: the caller brings the two snapshots and what happened between them.

Every part is the money it added (or took), in the book's currency, and the
parts add up to the change:

- **price**: shares held at the start, from their price then to their price
  at the end or the price they were sold for, at the start's exchange rate.
- **trades**: the same for shares bought (or sold short) in the period, from
  the market price their order met. The money a purchase moved from cash into
  shares is no gain and shows nowhere.
- **currency**: what the exchange rate added to both.
- **dividends**, **costs** (fees, slippage, financing) and **cash** (interest
  and other entries).
- **deposits**: money moved in less money moved out. Never a gain:
  :attr:`ValueChange.gain` leaves it out.
- **unexplained**: what is left over, by where it was found. Never folded
  into another part.

Sales close the shares held longest first. A short is a negative holding, so
one rule covers both sides.

What is left over is measured, not plugged, in three places:

- **shares**: the last snapshot holds more or fewer shares than the trades and
  splits lead to, at the end price. A trade is missing or counted twice.
- **cash**: the cash moved by more or less than the entries say.
- **prices**: a snapshot's total differs from its cash plus its shares at the
  prices known now: a price corrected later, a holding with no price, or a
  split booked late (the snapshot has old shares at new prices).
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from datetime import date
from typing import Literal

_EPS = 1e-9

MoveKind = Literal["dividend", "cost", "cash", "deposit"]


@dataclass(frozen=True)
class Line:
    """One holding in a snapshot. ``price`` is per unit in the holding's own
    currency, ``rate`` the book's currency per unit of that one."""

    quantity: float
    price: float | None
    rate: float | None


@dataclass(frozen=True)
class Snapshot:
    day: date
    cash: float
    #: The value the book reported, which every page shows.
    total: float
    lines: Mapping[str, Line] = field(default_factory=dict)


@dataclass(frozen=True)
class TradeEvent:
    symbol: str
    day: date
    #: Signed: a sale is negative. In the shares of the day it was made.
    quantity: float
    price: float
    rate: float | None
    #: In the book's currency, a cost is positive.
    fee: float = 0.0
    #: The market price when the order reached it. ``None``: not known, so
    #: the trade shows no slippage.
    arrival: float | None = None


@dataclass(frozen=True)
class SplitEvent:
    symbol: str
    ex_date: date
    #: The day of the snapshot that first shows the new share count.
    booked_on: date
    ratio: float


@dataclass(frozen=True)
class CashMove:
    """A cash entry, signed, in the book's currency."""

    kind: MoveKind
    amount: float
    symbol: str | None = None


@dataclass(frozen=True)
class Parts:
    price: float = 0.0
    currency: float = 0.0
    trades: float = 0.0
    dividends: float = 0.0
    costs: float = 0.0
    cash: float = 0.0
    deposits: float = 0.0
    unexplained: float = 0.0

    @property
    def total(self) -> float:
        return sum(getattr(self, f.name) for f in fields(self))

    def __add__(self, other: Parts) -> Parts:
        return Parts(**{f.name: getattr(self, f.name) + getattr(other, f.name) for f in fields(self)})  # fmt: skip


@dataclass(frozen=True)
class CostParts:
    """The costs by kind, each zero or negative (a refund is positive)."""

    fees: float
    slippage: float
    #: Financing, and fees that belong to no trade.
    other: float


@dataclass(frozen=True)
class Unexplained:
    shares: float
    cash: float
    prices: float


@dataclass(frozen=True)
class HoldingChange:
    symbol: str
    #: Its value in each snapshot. ``None`` without a price or a rate.
    start_value: float | None
    end_value: float | None
    parts: Parts


@dataclass(frozen=True)
class ValueChange:
    start: Snapshot
    end: Snapshot
    parts: Parts
    costs: CostParts
    unexplained: Unexplained
    #: Largest effect first.
    holdings: tuple[HoldingChange, ...]
    #: What belongs to no holding: deposits, interest, account fees and what
    #: is left over in the cash and the snapshots' own values.
    account: Parts
    #: Holdings with no price or rate, left out of price, currency and trades.
    unpriced: tuple[str, ...]

    @property
    def change(self) -> float:
        return self.end.total - self.start.total

    @property
    def gain(self) -> float:
        """The change with deposits and withdrawals taken out."""
        return self.parts.total - self.parts.deposits


@dataclass
class _Lot:
    quantity: float
    price: float
    rate: float
    #: Held at the start, or opened in the period.
    held: bool


@dataclass
class _Effects:
    """What one instrument's shares did between the snapshots."""

    price: float = 0.0
    currency: float = 0.0
    trades: float = 0.0
    slippage: float = 0.0
    share_gap: float = 0.0
    start_value: float = 0.0
    end_value: float = 0.0


class _Unpriced(Exception):
    """A price or a rate this instrument needs is not known."""


def explain_change(
    start: Snapshot,
    end: Snapshot,
    *,
    trades: Sequence[TradeEvent] = (),
    splits: Iterable[SplitEvent] = (),
    cash: Iterable[CashMove] = (),
) -> ValueChange:
    """Split ``end.total - start.total`` into its parts. ``trades`` and
    ``cash`` are what the second snapshot shows and the first does not."""
    trades_of: defaultdict[str, list[TradeEvent]] = defaultdict(list)
    for t in trades:
        trades_of[t.symbol].append(t)
    splits_of: defaultdict[str, list[SplitEvent]] = defaultdict(list)
    for s in splits:
        splits_of[s.symbol].append(s)
    moves_of: defaultdict[str | None, list[CashMove]] = defaultdict(list)
    for m in cash:
        moves_of[m.symbol].append(m)

    symbols = {*start.lines, *end.lines, *trades_of, *(s for s in moves_of if s is not None)}
    rows: list[HoldingChange] = []
    unpriced: list[str] = []
    known_cash = sum(m.amount for moves in moves_of.values() for m in moves)
    marked_start = marked_end = 0.0
    unpriced_cash = fees = slippage = shares = 0.0
    for symbol in sorted(symbols):
        mine = trades_of[symbol]
        spent = sum(t.quantity * t.price * t.rate for t in mine if t.rate is not None)
        fee = sum(t.fee for t in mine)
        known_cash -= spent + fee
        fees -= fee
        moves = _moves(moves_of[symbol])
        try:
            e = _effects(start, end, symbol, mine, splits_of[symbol])
        except _Unpriced:
            unpriced.append(symbol)
            unpriced_cash += spent
            parts = moves + Parts(costs=-fee)
            rows.append(HoldingChange(symbol, None, None, parts))
            continue
        marked_start += e.start_value
        marked_end += e.end_value
        slippage -= e.slippage
        shares += e.share_gap
        parts = moves + Parts(
            price=e.price,
            currency=e.currency,
            trades=e.trades,
            costs=-fee - e.slippage,
            unexplained=e.share_gap,
        )
        rows.append(HoldingChange(symbol, e.start_value, e.end_value, parts))

    cash_gap = (end.cash - start.cash) - known_cash
    # what each snapshot's own total holds beyond its cash and priced shares.
    # A holding with no price is in there, less what was paid for it.
    price_gap = (
        (end.total - end.cash - marked_end)
        - (start.total - start.cash - marked_start)
        - unpriced_cash
    )
    account = _moves(moves_of[None]) + Parts(unexplained=cash_gap + price_gap)
    parts = account
    for r in rows:
        parts += r.parts
    rows.sort(key=lambda r: (-abs(r.parts.total), r.symbol))
    return ValueChange(
        start=start,
        end=end,
        parts=parts,
        costs=CostParts(fees=fees, slippage=slippage, other=parts.costs - fees - slippage),
        unexplained=Unexplained(shares=shares, cash=cash_gap, prices=price_gap),
        holdings=tuple(rows),
        account=account,
        unpriced=tuple(unpriced),
    )


def _moves(moves: Iterable[CashMove]) -> Parts:
    by_kind: defaultdict[str, float] = defaultdict(float)
    for m in moves:
        by_kind[m.kind] += m.amount
    return Parts(
        dividends=by_kind["dividend"],
        costs=by_kind["cost"],
        cash=by_kind["cash"],
        deposits=by_kind["deposit"],
    )


def _effects(
    start: Snapshot,
    end: Snapshot,
    symbol: str,
    trades: Sequence[TradeEvent],
    splits: Sequence[SplitEvent],
) -> _Effects:
    """Follows one instrument's shares from the first snapshot to the last."""
    out = _Effects()
    lots: deque[_Lot] = deque()
    first = start.lines.get(symbol)
    if first is not None and abs(first.quantity) > _EPS:
        price, rate = _known(first)
        quantity = first.quantity
        for s in splits:
            if s.ex_date <= start.day < s.booked_on:
                quantity *= s.ratio  # its price is already the one after the split
        out.start_value = quantity * price * rate
        lots.append(_Lot(quantity, price, rate, held=True))

    #: Shares a split added that the last snapshot does not show yet.
    unbooked = 0.0
    due = [s for s in splits if start.day < s.ex_date <= end.day]
    # on one day the split comes first: the trades are made in the new shares
    events: list[tuple[date, int, SplitEvent | TradeEvent]] = [
        *((s.ex_date, 0, s) for s in due),
        *((t.day, 1, t) for t in trades),
    ]
    for _, _, event in sorted(events, key=lambda e: e[:2]):
        if isinstance(event, SplitEvent):
            for lot in lots:
                if event.booked_on > end.day:
                    unbooked += lot.quantity * (event.ratio - 1.0)
                lot.quantity *= event.ratio
                lot.price /= event.ratio
        else:
            _trade(out, lots, event)

    held = sum(lot.quantity for lot in lots)
    last = end.lines.get(symbol)
    recorded = (last.quantity if last is not None else 0.0) + unbooked
    if last is not None and last.quantity == 0 and (last.price is None or last.rate is None):
        last = None  # nothing held and no price: the same as no line
    if last is None and abs(held) <= _EPS * _size(first, trades):
        return out
    if last is None:
        raise _Unpriced(symbol)  # shares nobody can mark: their sale is missing
    price, rate = _known(last)
    for lot in lots:
        _close(out, lot, lot.quantity, price, rate)
    out.share_gap = (recorded - held) * price * rate
    out.end_value = recorded * price * rate
    return out


def _known(line: Line) -> tuple[float, float]:
    if line.price is None or line.rate is None:
        raise _Unpriced
    return line.price, line.rate


def _size(first: Line | None, trades: Sequence[TradeEvent]) -> float:
    return 1.0 + abs(first.quantity if first else 0.0) + sum(abs(t.quantity) for t in trades)


def _trade(out: _Effects, lots: deque[_Lot], trade: TradeEvent) -> None:
    """Close opposite lots, longest held first, then open the rest."""
    if trade.rate is None:
        raise _Unpriced(trade.symbol)
    price = trade.arrival if trade.arrival is not None else trade.price
    out.slippage += trade.quantity * (trade.price - price) * trade.rate
    left = trade.quantity
    while lots and left * lots[0].quantity < 0:
        lot = lots[0]
        closed = lot.quantity if abs(lot.quantity) <= abs(left) else -left
        _close(out, lot, closed, price, trade.rate)
        left += closed
        lot.quantity -= closed
        if lot.quantity == 0:
            lots.popleft()
    if left:
        lots.append(_Lot(left, price, trade.rate, held=False))


def _close(out: _Effects, lot: _Lot, quantity: float, price: float, rate: float) -> None:
    """``quantity`` of ``lot`` valued at ``price`` and ``rate``: what the
    price made at the rate it opened at, then what the rate made."""
    moved = quantity * (price - lot.price) * lot.rate
    if lot.held:
        out.price += moved
    else:
        out.trades += moved
    out.currency += quantity * price * (rate - lot.rate)
