"""The gap between a real result and its replayed backtest, split by cause
(REQ-LEAD-GAP-10, P22). Pure.

Each session brings both results in money, what the replay traded, what the
real book sent and got, and the closes before and after. The gap is
``real_pnl - replay_pnl``. Every named part is worked out from the orders on
its own, and ``unexplained`` is what is left over. The parts adding up
proves nothing, since one of them is the rest, so the size of the rest is
the measure: a month whose rest is larger than 10 basis points of its
value, or 20% of its gap when that is larger, says Not explained.

How an order splits. Per order, with ``s`` +1 for a buy and -1 for a sell,
real minus replay over the session is::

    s * filled * (replay_price - real_price)          price
    - (commission + tax - replay_fees)                 costs
    - fx_cost                                          currency
    s * (filled - sent) * (close - replay_price)       not filled
    s * (sent - replay_qty) * (close - replay_price)   blocked or rounded,
                                                       or halts and people

A quantity the real book did not get stays a difference in holdings, so on
every later session it earns ``delta * (close - previous close)`` for the
cause that made it. A later order that closes such a difference (the replay
sells what the real book never bought) is booked to the old cause. A manual
order is all ``halts_and_people``, and so is what a person's change to the
portfolio, or the days a deposit waits before it is invested, made
different. A real order the replay never made closes older differences
first, and its costs are costs. Anything else the split cannot name is left
to ``unexplained``.

A split of a share scales the differences held in it, and a dividend pays
them, each to the cause that made the difference.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Part = Literal[
    "costs",
    "price",
    "currency",
    "blocked_or_rounded",
    "not_filled",
    "halts_and_people",
    "revised_data",
    "unexplained",
]

#: The parts of a gap, in the order a page lists them.
PARTS: tuple[Part, ...] = (
    "costs",
    "price",
    "currency",
    "blocked_or_rounded",
    "not_filled",
    "halts_and_people",
    "revised_data",
    "unexplained",
)

#: Why a real order sent another number of shares than the replay asked
#: for. ``changed``: a person changed the portfolio since its first day.
Reason = Literal["sent", "blocked", "rounded", "halted", "changed"]
Side = Literal["buy", "sell"]

#: The rest that is still fine: this share of the month's value ...
LIMIT_OF_VALUE = 0.0010
#: ... or this share of the month's gap, whichever is larger.
LIMIT_OF_GAP = 0.20


@dataclass(frozen=True)
class ReplayOrder:
    """An order the replayed backtest filled, at its own price and fees."""

    ticker: str
    side: Side
    quantity: float
    price: float
    fees: float = 0.0


@dataclass(frozen=True)
class RealOrder:
    """An order of the real book. ``quantity`` is what was sent, ``filled``
    what came back at ``price`` (the mean, in the book's currency).
    ``fx_cost`` is what converting the money cost against the replay's rate.
    ``reason`` says why fewer shares than the replay's were sent, and a
    manual order is a person's own."""

    ticker: str
    side: Side
    quantity: float
    filled: float
    price: float
    commission: float = 0.0
    tax: float = 0.0
    fx_cost: float = 0.0
    reason: Reason = "sent"
    manual: bool = False


class SessionGap(BaseModel):
    """One session of a real book and its replay, money in the book's
    currency. ``revised_data`` and ``currency`` are parts of the gap worked
    out before the split, signed as parts of the gap: what data revised after
    the session moved, and what exchange rates did to the holdings.
    ``rescaled`` is the holdings difference (real minus replay) a deposit or
    withdrawal opened at the start of the session."""

    model_config = ConfigDict(frozen=True)

    day: date
    value: float = Field(description="The real book's value at the start of the session.")
    real_pnl: float
    replay_pnl: float
    replay_orders: tuple[ReplayOrder, ...] = ()
    real_orders: tuple[RealOrder, ...] = ()
    previous_closes: Mapping[str, float] = Field(default_factory=dict)
    closes: Mapping[str, float] = Field(default_factory=dict)
    revised_data: float = 0.0
    currency: float = 0.0
    rescaled: Mapping[str, float] = Field(default_factory=dict)
    #: New shares per old share, and the dividend per (new) share, of the
    #: tickers that had one in this session.
    splits: Mapping[str, float] = Field(default_factory=dict)
    dividends: Mapping[str, float] = Field(default_factory=dict)


class SessionSplit(BaseModel):
    """One session's gap and its parts, in money."""

    model_config = ConfigDict(frozen=True)

    day: date
    value: float
    gap: float
    parts: dict[Part, float]


class MonthGap(BaseModel):
    """One calendar month: the gap and its parts in basis points of the
    value at the start of the month, the limit for the rest, and the
    verdict."""

    model_config = ConfigDict(frozen=True)

    month: str
    sessions: int
    value: float
    gap_bps: float
    parts_bps: dict[Part, float]
    limit_bps: float
    explained: bool
    verdict: Literal["Explained", "Not explained"]


def _sign(side: Side) -> float:
    return 1.0 if side == "buy" else -1.0


class _Differences:
    """Holdings the real book has more (+) or fewer (-) than the replay,
    per ticker, each tagged with the cause that made it, oldest first."""

    def __init__(self) -> None:
        self._lots: dict[str, list[tuple[Part, float]]] = defaultdict(list)

    def carry(self, session: SessionGap, out: dict[Part, float]) -> None:
        """What every held difference earned from one close to the next."""
        for ticker, lots in self._lots.items():
            ratio = session.splits.get(ticker, 1.0)
            if ratio != 1.0:
                lots[:] = [(cause, qty * ratio) for cause, qty in lots]
            before, after = session.previous_closes.get(ticker), session.closes.get(ticker)
            if before is None or after is None:
                continue  # no price, left to the rest
            move = after - before / ratio + session.dividends.get(ticker, 0.0)
            for cause, qty in lots:
                out[cause] += qty * move

    def add(self, ticker: str, qty: float, cause: Part) -> list[tuple[Part, float]]:
        """Book ``qty`` (real minus replay) for ``ticker``. Returns how much
        of it went to each cause: first it closes older differences of the
        other sign, oldest first, and the rest is a new one for ``cause``."""
        booked: list[tuple[Part, float]] = []
        lots = self._lots[ticker]
        left = qty
        while left and lots and lots[0][1] * left < 0:
            old_cause, old_qty = lots[0]
            used = -old_qty if abs(old_qty) <= abs(left) else left
            booked.append((old_cause, used))
            rest = old_qty + used
            if abs(rest) < 1e-12:
                lots.pop(0)
            else:
                lots[0] = (old_cause, rest)
            left -= used
        if abs(left) > 1e-12:
            lots.append((cause, left))
            booked.append((cause, left))
        if not lots:
            del self._lots[ticker]
        return booked


def _shortfall_cause(reason: Reason) -> Part:
    if reason in ("halted", "changed"):
        return "halts_and_people"
    if reason in ("blocked", "rounded"):
        return "blocked_or_rounded"
    return "unexplained"


def split_sessions(sessions: Iterable[SessionGap]) -> list[SessionSplit]:
    """Each session's gap split by cause, in money, oldest first."""
    held = _Differences()
    out: list[SessionSplit] = []
    for session in sorted(sessions, key=lambda s: s.day):
        parts: dict[Part, float] = dict.fromkeys(PARTS, 0.0)
        for ticker, qty in session.rescaled.items():
            held.add(ticker, qty, "halts_and_people")
        held.carry(session, parts)
        real_by_key: dict[tuple[str, str], list[RealOrder]] = defaultdict(list)
        for order in session.real_orders:
            if order.manual:
                _alone(order, session.closes, held, parts, "halts_and_people")
            else:
                real_by_key[(order.ticker, order.side)].append(order)
        for replay in session.replay_orders:
            matched = real_by_key.pop((replay.ticker, replay.side), [])
            _match(replay, matched, session.closes, held, parts)
        for orders in real_by_key.values():  # real orders the replay never made
            for order in orders:
                _alone(order, session.closes, held, parts, _shortfall_cause(order.reason))
        parts["revised_data"] += session.revised_data
        parts["currency"] += session.currency
        gap = session.real_pnl - session.replay_pnl
        parts["unexplained"] = gap - sum(v for k, v in parts.items() if k != "unexplained")
        out.append(SessionSplit(day=session.day, value=session.value, gap=gap, parts=parts))
    return out


def _alone(
    order: RealOrder,
    closes: Mapping[str, float],
    held: _Differences,
    parts: dict[Part, float],
    cause_of_new: Part,
) -> None:
    """A real order the replay did not make: a person's own, or one with a
    cause of its own."""
    s = _sign(order.side)
    close = closes.get(order.ticker)
    parts["costs"] -= order.commission + order.tax
    parts["currency"] -= order.fx_cost
    for cause, qty in held.add(order.ticker, s * order.filled, cause_of_new):
        if close is not None:
            parts[cause] += qty * (close - order.price)


def _match(
    replay: ReplayOrder,
    real: Sequence[RealOrder],
    closes: Mapping[str, float],
    held: _Differences,
    parts: dict[Part, float],
) -> None:
    s = _sign(replay.side)
    close = closes.get(replay.ticker)
    sent = sum(o.quantity for o in real)
    filled = sum(o.filled for o in real)
    parts["costs"] -= sum(o.commission + o.tax for o in real) - replay.fees
    parts["currency"] -= sum(o.fx_cost for o in real)
    parts["price"] += sum(s * o.filled * (replay.price - o.price) for o in real)
    reason: Reason = "sent"
    for order in real:
        if order.reason != "sent":
            reason = order.reason
            break
    shortfalls: list[tuple[float, Part]] = [
        (s * (sent - replay.quantity), _shortfall_cause(reason)),
        (s * (filled - sent), "not_filled"),
    ]
    for qty, cause in shortfalls:
        if not qty:
            continue
        for booked_cause, booked in held.add(replay.ticker, qty, cause):
            if close is not None:
                parts[booked_cause] += booked * (close - replay.price)


def split_gap(sessions: Iterable[SessionGap]) -> list[MonthGap]:
    """The gap of each calendar month split by cause, oldest month first."""
    return month_gaps(split_sessions(sessions))


def month_gaps(split_days: Iterable[SessionSplit]) -> list[MonthGap]:
    """The sessions' splits added up per calendar month, oldest first."""
    by_month: dict[str, list[SessionSplit]] = defaultdict(list)
    for split in sorted(split_days, key=lambda s: s.day):
        by_month[split.day.strftime("%Y-%m")].append(split)
    months: list[MonthGap] = []
    for month, splits in sorted(by_month.items()):
        value = splits[0].value
        gap = sum(s.gap for s in splits)
        money: dict[Part, float] = {p: sum(s.parts[p] for s in splits) for p in PARTS}
        limit = max(LIMIT_OF_VALUE * abs(value), LIMIT_OF_GAP * abs(gap))
        explained = abs(money["unexplained"]) <= limit + 1e-9
        bps = 1e4 / value if value else 0.0
        months.append(
            MonthGap(
                month=month,
                sessions=len(splits),
                value=value,
                gap_bps=gap * bps,
                parts_bps={p: v * bps for p, v in money.items()},
                limit_bps=limit * bps,
                explained=explained,
                verdict="Explained" if explained else "Not explained",
            )
        )
    return months
