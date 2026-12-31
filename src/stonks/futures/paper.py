"""A paper futures book that marks, rolls and sizes (REQ-LEAD-FUT-3, -4).

The book holds whole contracts and cash. Futures settle every day, so
:meth:`FuturesPaperBook.mark` moves each day's price change times the
multiplier into cash, and the book's value is its cash.

:meth:`FuturesPaperBook.roll_due` runs every session before anything else.
A held contract that is due (``roll_sessions`` sessions or fewer before
the earlier of its first notice and last trade day, :mod:`.roll`) is
closed and the same contract value opens on the next contract. With no
next contract it is only closed. A roll that does not finish (no price to
close at, a fill that fails, or nothing opened after the close) raises a
:class:`RollAlert` the same day, passed to ``alert``; so does a contract
that leaves later than ``roll_sessions`` sessions before its deadline. :func:`roll_alert_event` turns one
into a high urgency notice for the portfolio's owner.

Fills are paper fills: at the session's price, less ``slippage_ticks``
ticks against the trade, plus ``commission`` per contract. Roll fills are
counted apart from other trades, so the roll cost has its own line.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from stonks.core.futures import FuturesContract
from stonks.futures.roll import SessionsLeft, is_due, next_contract, weekday_sessions
from stonks.futures.settings import FuturesSettings
from stonks.futures.sizing import FuturesTarget, SizedBook, size_book
from stonks.logging import get_logger

__all__ = [
    "FillFailed",
    "FuturesFill",
    "FuturesPaperBook",
    "RollAlert",
    "RollOutcome",
    "roll_alert_event",
]

_log = get_logger("stonks.futures.paper")

FillKind = Literal["trade", "roll"]


class FillFailed(RuntimeError):
    """A paper fill that did not happen."""


@dataclass(frozen=True)
class FuturesFill:
    day: date
    symbol: str
    quantity: int
    price: float
    cost: float
    kind: FillKind


@dataclass(frozen=True)
class RollOutcome:
    day: date
    symbol: str
    status: Literal["rolled", "closed", "failed"]
    into: str | None = None
    text: str = ""


@dataclass(frozen=True)
class RollAlert:
    day: date
    symbol: str
    text: str
    portfolio_id: str | None = None


#: ``(symbol, signed contracts, price) -> fill price``. Raise to fail it.
FillHook = Callable[[str, int, float], float]


def _paper_fill(symbol: str, quantity: int, price: float) -> float:
    return price


@dataclass
class FuturesPaperBook:
    cash: float
    contracts: dict[str, FuturesContract]
    settings: FuturesSettings = field(default_factory=FuturesSettings)
    sessions_left: SessionsLeft = weekday_sessions
    portfolio_id: str | None = None
    alert: Callable[[RollAlert], None] | None = None
    fill_hook: FillHook = _paper_fill
    positions: dict[str, int] = field(default_factory=dict)
    last_price: dict[str, float] = field(default_factory=dict)
    trade_cost: float = 0.0
    roll_cost: float = 0.0
    fills: list[FuturesFill] = field(default_factory=list)
    alerts: list[RollAlert] = field(default_factory=list)
    #: False while a halt stops new positions: a due contract is closed and
    #: nothing opens in its place.
    may_open: bool = True

    # ---- valuation ---------------------------------------------------------------

    @property
    def equity(self) -> float:
        return self.cash

    def mark(self, prices: Mapping[str, float]) -> None:
        """Settle the day's price change of every held contract. A contract
        with no price today keeps yesterday's mark."""
        for symbol, qty in self.positions.items():
            price = prices.get(symbol)
            if price is None or price != price:
                continue
            last = self.last_price.get(symbol)
            if qty and last is not None:
                self.cash += qty * (price - last) * self.contracts[symbol].notional_per_point
            self.last_price[symbol] = price
        for symbol, price in prices.items():
            if symbol in self.contracts and price == price:
                self.last_price.setdefault(symbol, price)

    # ---- fills ---------------------------------------------------------------------

    def _fill(self, day: date, symbol: str, quantity: int, price: float, kind: FillKind) -> bool:
        if not quantity:
            return True
        contract = self.contracts[symbol]
        try:
            filled = float(self.fill_hook(symbol, quantity, price))
        except Exception as exc:
            _log.warning("futures.paper.fill_failed", symbol=symbol, error=str(exc))
            return False
        point = contract.notional_per_point
        slip = self.settings.slippage_ticks * float(contract.tick_size or 0.0) * point
        cost = abs(quantity) * (self.settings.commission + slip)
        # The fill price differs from the mark: the difference is P&L now.
        self.cash += quantity * (price - filled) * point - cost
        self.last_price[symbol] = price
        self.positions[symbol] = self.positions.get(symbol, 0) + quantity
        if not self.positions[symbol]:
            del self.positions[symbol]
        if kind == "roll":
            self.roll_cost += cost
        else:
            self.trade_cost += cost
        self.fills.append(FuturesFill(day, symbol, quantity, filled, cost, kind))
        return True

    def _raise(self, day: date, symbol: str, text: str) -> None:
        alert = RollAlert(day, symbol, text, self.portfolio_id)
        self.alerts.append(alert)
        _log.warning("futures.paper.roll_alert", symbol=symbol, detail=text)
        if self.alert is not None:
            try:
                self.alert(alert)
            except Exception as exc:  # an alert that fails must not stop the book
                _log.error("futures.paper.alert_failed", symbol=symbol, error=str(exc))

    # ---- rolls ---------------------------------------------------------------------

    def roll_due(self, day: date, prices: Mapping[str, float]) -> list[RollOutcome]:
        """Roll or close every held contract that is due on ``day``."""
        outcomes: list[RollOutcome] = []
        cfg = self.settings
        for symbol, qty in sorted(self.positions.items()):
            contract = self.contracts[symbol]
            if not qty or not is_due(contract, day, cfg.roll_sessions, self.sessions_left):
                continue
            late = (
                contract.priceable
                and self.sessions_left(day, contract.deadline) < cfg.roll_sessions
            )
            price = prices.get(symbol)
            if price is None or price != price:
                text = f"{symbol} is due to roll but has no price today, so it is still held"
                self._raise(day, symbol, text)
                outcomes.append(RollOutcome(day, symbol, "failed", text=text))
                continue
            target = next_contract(
                self.contracts.values(),
                contract.root,
                day,
                cfg.roll_sessions,
                prices,
                sessions_left=self.sessions_left,
                after=contract.deadline if contract.priceable else None,
            )
            if not self.may_open:
                target = None
            value = qty * price * contract.notional_per_point
            if not self._fill(day, symbol, -qty, price, "roll"):
                text = f"closing {symbol} failed, so it is still held"
                self._raise(day, symbol, text)
                outcomes.append(RollOutcome(day, symbol, "failed", text=text))
                continue
            if late:
                text = f"{symbol} left later than {cfg.roll_sessions} sessions before its last day"
                self._raise(day, symbol, text)
            if target is None:
                why = "no next contract" if self.may_open else "new positions are stopped"
                outcomes.append(RollOutcome(day, symbol, "closed", text=f"{symbol} closed: {why}"))
                continue
            new_price = prices[target.symbol]
            sized = size_book(
                [FuturesTarget(target, new_price, value / self.equity if self.equity > 0 else 0)],
                self.equity,
                cfg,
            )
            new_qty = sized.contracts.get(target.symbol, 0)
            if new_qty == 0 or not self._fill(day, target.symbol, new_qty, new_price, "roll"):
                text = f"{symbol} closed but opening {target.symbol} failed"
                self._raise(day, symbol, text)
                outcomes.append(RollOutcome(day, symbol, "failed", into=target.symbol, text=text))
                continue
            outcomes.append(
                RollOutcome(day, symbol, "rolled", into=target.symbol, text=f"{symbol} rolled")
            )
        return outcomes

    # ---- targets -------------------------------------------------------------------

    def rebalance(
        self, day: date, prices: Mapping[str, float], front: FuturesContract, weight: float
    ) -> SizedBook:
        """Hold ``weight`` of the book in ``front`` and nothing else.

        A contract that cannot be closed today (no price, or its fill
        fails) is still held at its full value. Until it is gone the front
        position may shrink but not grow, so the total never passes the
        book's value (REQ-LEAD-FUT-3)."""
        for symbol, qty in sorted(self.positions.items()):
            if symbol != front.symbol and symbol in prices:
                self._fill(day, symbol, -qty, prices[symbol], "trade")
        sized = size_book(
            [FuturesTarget(front, prices[front.symbol], weight)], self.equity, self.settings
        )
        want = sized.contracts.get(front.symbol, 0)
        have = self.positions.get(front.symbol, 0)
        if any(q for s, q in self.positions.items() if s != front.symbol):
            want = 0 if want * have <= 0 else min(want, have, key=abs)
        self._fill(day, front.symbol, want - have, prices[front.symbol], "trade")
        return sized


def roll_alert_event(alert: RollAlert) -> Any:
    """A high urgency notice for the portfolio's owner. No tickers or
    amounts leave the server: the details are in the console."""
    from stonks.notify.events import Audience, Event

    if alert.portfolio_id is None:
        raise ValueError("a roll alert needs a portfolio to tell its owner")
    return Event(
        category="risk",
        level="error",
        urgency="high",
        title="A futures roll did not finish",
        body=(
            "A paper future could not be rolled or closed on time. No real money is involved. "
            "Stonks tries again after the next session."
        ),
        audience=Audience.owner_of(alert.portfolio_id),
        dedupe_key=f"futures:roll:{alert.portfolio_id}:{alert.symbol}:{alert.day.isoformat()}",
        deep_link="/notifications",
        portfolio_id=alert.portfolio_id,
    )
