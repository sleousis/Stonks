"""Practice at an exchange that has no test account (REQ-LEAD-COIN-18).

:class:`PracticeBroker` is the ``Broker`` of a portfolio at the
``exchange_practice`` stage. It asks the exchange for prices, fees,
minimums and steps, fills each order inside Stonks, and sends the exchange
nothing. The order paths, the ledger, reconciliation and the gate days see
an ordinary broker account.

- A **market** order fills at once at the ask (a buy) or the bid (a sell)
  and pays the taker fee.
- A **limit** order that crosses the quote fills the same way. Any other
  one rests, and fills at its limit with the maker fee when a later look
  finds the quote there. An order for the day ends 24 hours later.
- The size is cut to the exchange's step. An order below its minimum
  amount or cost is refused, and so is one the cash or the coins do not
  cover, as the exchange would.

What it does not know: how deep the book is, how long an order waits, and
what happened between two looks. So practice never proves that a real
order fills. The check-only step and the first small orders
(``production.live.order_checks`` and ``first_orders``) come after it.

The book lives in the state DB (``practice_books``, ``practice_orders``),
so every process sees the same one. An order the exchange itself still
works from an earlier stage can be looked up and cancelled here too.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.types import Fill, Order, Portfolio
from stonks.execution.brokers.base import (
    QTY_EPSILON,
    BrokerError,
    BrokerOpenOrder,
    BrokerOrderState,
    BrokerUnavailableError,
    LiveAccountState,
    LookupPlace,
    MarketState,
    MarketStateSource,
    OrderRejectedError,
    Quote,
    StopSupport,
    refuse_paused,
    stop_support_of,
)
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.portfolio.lots import InstrumentLot
    from stonks.store.state import SqliteState

__all__ = [
    "MarketTerms",
    "PracticeBroker",
    "PracticeVenue",
    "exchange_lots",
    "on_steps",
    "open_practice_book",
    "smallest_order",
]

_log = get_logger("stonks.execution.brokers.practice")

#: How long an order for the day rests. Coins trade around the clock.
_DAY = timedelta(hours=24)


@dataclass(frozen=True)
class MarketTerms:
    """What an exchange asks of an order in one market, read from it."""

    #: The smallest amount of the coin, and the step amounts move in.
    min_quantity: float
    quantity_step: float
    #: The smallest order value, in the quote currency.
    min_cost: float
    price_step: float
    #: The first fee tier, as a share of the order's value.
    maker_fee: float
    taker_fee: float


@runtime_checkable
class PracticeVenue(Protocol):
    """What practice, the check-only step and the first small orders ask of
    the real broker of an exchange with no test account."""

    @property
    def currency(self) -> str:
        """The account's quote currency."""
        ...

    def market_terms(self, ticker: str) -> MarketTerms:
        """The exchange's own numbers. A missing one raises: practice never
        guesses a fee or a minimum."""
        ...

    def quotes(self, tickers: Sequence[str]) -> Mapping[str, Quote]: ...

    def check_rules(self, order: Order) -> None:
        """Raise :class:`OrderRejectedError` for an order the adapter would
        not send (a short sale, a stopped key, an unknown order type)."""
        ...

    def check_order(self, order: Order) -> None:
        """Send ``order`` in the exchange's check-only mode: nothing trades.
        Raises when the exchange would refuse it, or has no such mode."""
        ...


def on_steps(value: float, step: float, rounding: str) -> float:
    """``value`` on the grid of ``step``, in decimals so 0.1 stays 0.1. What
    float sums leave after the twelfth place is noise, not a part of it."""
    if step <= 0:
        return value
    size = Decimal(str(step))
    return float(
        (Decimal(str(round(value, 12))) / size).to_integral_value(rounding=rounding) * size
    )


def exchange_lots(venue: PracticeVenue, tickers: Sequence[str]) -> dict[str, InstrumentLot]:
    """The current step and smallest order of each coin ``venue`` trades. A
    coin it lists in no market, or gives no numbers for, is left out."""
    from stonks.portfolio.lots import InstrumentLot

    out: dict[str, InstrumentLot] = {}
    for ticker in tickers:
        try:
            terms = venue.market_terms(ticker)
        except BrokerError as exc:
            _log.warning("practice.no_terms", ticker=ticker, error=str(exc))
            continue
        out[ticker] = InstrumentLot(
            fractional=True,
            step=terms.quantity_step or None,
            min_quantity=terms.min_quantity or None,
            min_notional=terms.min_cost or None,
            exact=True,
        )
    return out


def smallest_order(terms: MarketTerms, price: float, *, headroom: float = 0.10) -> float:
    """The smallest amount the exchange takes at ``price``, up to its step.
    ``headroom`` keeps an order that is only just worth the minimum value
    above it when the price moves before it arrives."""
    if price <= 0 or not math.isfinite(price):
        raise ValueError("the smallest order needs a price")
    by_value = terms.min_cost * (1.0 + headroom) / price
    size = on_steps(max(terms.min_quantity, by_value), terms.quantity_step, ROUND_CEILING)
    return size if size > 0 else terms.quantity_step


def open_practice_book(
    state: SqliteState, portfolio_id: str, *, cash: float, currency: str, clock: Clock
) -> int:
    """The practice book of the portfolio's current stay at the stage, made
    from ``cash`` when it has none yet. Coming back to the stage starts a
    new one."""
    with state.transaction():
        rows = state.sql(
            "SELECT id FROM live_stage_changes WHERE portfolio_id = ? AND to_stage ="
            " 'exchange_practice' ORDER BY id DESC LIMIT 1",
            [portfolio_id],
        )
        if not rows:
            raise ValueError(f"portfolio {portfolio_id!r} never entered the practice stage")
        change = int(rows[0]["id"])
        found = state.sql("SELECT id FROM practice_books WHERE stage_change_id = ?", [change])
        if found:
            return int(found[0]["id"])
        cur = state.execute(
            "INSERT INTO practice_books (portfolio_id, stage_change_id, currency, start_cash,"
            " started_at) VALUES (?, ?, ?, ?, ?)",
            [portfolio_id, change, currency, float(cash), _iso(clock.now())],
        )
        return int(cur.lastrowid or 0)


class PracticeBroker:
    """Fills one portfolio's orders from an exchange's live quotes."""

    #: Nothing here reaches the exchange.
    real_money = False

    def __init__(
        self,
        venue: Any,
        state: SqliteState,
        *,
        portfolio_id: str,
        book_id: int,
        clock: Clock = SYSTEM_CLOCK,
    ) -> None:
        self._venue: PracticeVenue = venue
        #: The real adapter, for orders it still works from before.
        self._real: Any = venue
        self._state = state
        self._portfolio_id = portfolio_id
        self._book = book_id
        self._clock = clock
        row = state.sql("SELECT currency, start_cash FROM practice_books WHERE id = ?", [book_id])
        self._currency = str(row[0]["currency"])
        self._start = float(row[0]["start_cash"])

    @property
    def stop_support(self) -> StopSupport | None:
        """Practice holds a stop only where the exchange would."""
        return stop_support_of(self._real)

    @property
    def venue(self) -> PracticeVenue:
        return self._venue

    @property
    def order_lookup_covers(self) -> frozenset[LookupPlace]:
        """The practice book holds every practice order, and an older order
        is looked for at the exchange."""
        return self._real.order_lookup_covers

    def __repr__(self) -> str:
        return f"PracticeBroker(portfolio_id={self._portfolio_id!r})"

    # ---- Broker protocol -----------------------------------------------------------------

    def fetch_portfolio(self) -> Portfolio:
        self._settle()
        cash, coins = self._holdings()
        return Portfolio(cash=cash, positions=coins)

    def place_order(self, order: Order) -> Fill | None:
        self._venue.check_rules(order)
        if self._row(order.client_id) is not None:
            return None  # a repeat is a no-op, as the Broker contract asks
        if isinstance(self._venue, MarketStateSource):
            refuse_paused(self._venue, order)  # practice waits where a real order would
        terms = self._venue.market_terms(order.ticker)
        quote = self._quote(order.ticker)
        ask, bid = quote
        quantity = on_steps(order.quantity, terms.quantity_step, ROUND_FLOOR)
        limit = None
        if order.order_type == "limit":
            if order.limit_price is None or order.limit_price <= 0:
                raise OrderRejectedError("a limit order needs a price")
            rounding = ROUND_FLOOR if order.side == "buy" else ROUND_CEILING
            limit = on_steps(order.limit_price, terms.price_step, rounding)
        now_price = ask if order.side == "buy" else bid
        crosses = limit is None or _reached(order.side, limit, ask, bid)
        price = now_price if crosses or limit is None else limit
        self._check_size(order, quantity, price, terms)
        if not crosses and order.time_in_force == "ioc":
            status = "cancelled"
        else:
            status = "filled" if crosses else "open"
        fee = quantity * price * terms.taker_fee if status == "filled" else 0.0
        now = self._clock.now()
        rests_a_day = status == "open" and order.time_in_force != "gtc"
        with self._state.transaction():
            if self._row(order.client_id) is not None:
                return None  # another process took it a moment ago
            self._check_cover(order, quantity, price, terms)
            self._state.execute(
                "INSERT INTO practice_orders (client_id, book_id, portfolio_id, ticker, side,"
                " order_type, quantity, limit_price, maker_rate, placed_at, expires_at, status,"
                " price, fee, done_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [order.client_id, self._book, self._portfolio_id, order.ticker, order.side,
                 order.order_type, quantity, limit, terms.maker_fee, _iso(now),
                 _iso(now + _DAY) if rests_a_day else None, status,
                 price if status == "filled" else None, fee,
                 None if status == "open" else _iso(now)],
            )  # fmt: skip
        _log.info("practice.order", portfolio_id=self._portfolio_id, client_id=order.client_id,
                  ticker=order.ticker, side=order.side, status=status)  # fmt: skip
        return None

    def reconcile(self) -> list[Fill]:
        """Fills come through ``get_order_state`` (the order-state path)."""
        return []

    # ---- capabilities --------------------------------------------------------------------

    def get_order_state(self, client_id: str) -> BrokerOrderState | None:
        row = self._row(client_id)
        if row is None:
            return self._real.get_order_state(client_id)
        if row["status"] == "open":
            self._settle()
            row = self._row(client_id)
            assert row is not None
        status = str(row["status"])
        filled = float(row["quantity"]) if status == "filled" else 0.0
        return BrokerOrderState(
            client_id=client_id,
            broker_order_id=f"practice-{client_id}",
            ticker=str(row["ticker"]),
            side=row["side"],
            status={"open": "pending", "filled": "filled"}.get(status, "cancelled"),  # type: ignore[arg-type]
            quantity=float(row["quantity"]),
            filled_quantity=filled,
            avg_fill_price=float(row["price"]) if filled else None,
            updated_at=_when(row["done_at"] or row["placed_at"]),
            state="accepted" if status == "open" else status,  # type: ignore[arg-type]
            fee=float(row["fee"]),
        )

    def cancel_order(self, client_id: str) -> bool:
        if self._row(client_id) is None:
            return bool(self._real.cancel_order(client_id))
        cur = self._state.execute(
            "UPDATE practice_orders SET status = 'cancelled', done_at = ?"
            " WHERE client_id = ? AND status = 'open'",
            [_iso(self._clock.now()), client_id],
        )
        return cur.rowcount > 0

    def open_orders(self) -> Sequence[BrokerOpenOrder]:
        """The practice orders that rest, and any order of ours the exchange
        still works from before. Orders placed by hand there are not part of
        the practice book."""
        self._settle()
        mine = [
            BrokerOpenOrder(
                broker_order_id=f"practice-{r['client_id']}",
                client_id=str(r["client_id"]),
                ticker=str(r["ticker"]),
                side=r["side"],
                quantity=float(r["quantity"]),
                state="accepted",
            )
            for r in self._open()
        ]
        return [*mine, *(o for o in self._real.open_orders() if o.client_id is not None)]

    def fetch_account(self) -> LiveAccountState:
        self._settle()
        cash, coins = self._holdings()
        value = 0.0
        if coins:
            quotes = self._venue.quotes(sorted(coins))
            for ticker, quantity in coins.items():
                price = quotes[ticker].reference if ticker in quotes else None
                if not price:
                    # a value that is too low looks like a loss
                    raise BrokerUnavailableError(f"no price for {ticker} right now")
                value += quantity * price
        free = max(cash - self._held_cash(), 0.0)
        return LiveAccountState(
            equity=cash + value,
            cash=cash,
            settled_cash=cash,
            available_funds=free,
            buying_power=free,
            currency=self._currency,
            account_type="cash",
        )

    def quotes(self, tickers: Sequence[str]) -> Mapping[str, Quote]:
        return self._venue.quotes(tickers)

    def market_states(self, tickers: Sequence[str]) -> Mapping[str, MarketState]:
        """The exchange's own answer: practice waits where it is closed."""
        if not isinstance(self._venue, MarketStateSource):
            return {}
        return self._venue.market_states(tickers)

    def lot_specs(self, tickers: Sequence[str]) -> Mapping[str, InstrumentLot]:
        """The exchange's own steps and smallest orders."""
        return exchange_lots(self._venue, tickers)

    def close(self) -> None:
        self._real.close()

    # ---- the book ------------------------------------------------------------------------

    def _row(self, client_id: str) -> Any | None:
        rows = self._state.sql("SELECT * FROM practice_orders WHERE client_id = ?", [client_id])
        return rows[0] if rows else None

    def _open(self) -> list[Any]:
        return list(
            self._state.sql(
                "SELECT * FROM practice_orders WHERE book_id = ? AND status = 'open'"
                " ORDER BY placed_at, client_id",
                [self._book],
            )
        )

    def _holdings(self) -> tuple[float, dict[str, float]]:
        cash = self._start
        coins: dict[str, float] = {}
        for r in self._state.sql(
            "SELECT ticker, side, quantity, price, fee FROM practice_orders"
            " WHERE book_id = ? AND status = 'filled'",
            [self._book],
        ):
            sign = 1.0 if r["side"] == "buy" else -1.0
            quantity = float(r["quantity"])
            cash -= sign * quantity * float(r["price"]) + float(r["fee"])
            coins[r["ticker"]] = coins.get(r["ticker"], 0.0) + sign * quantity
        return cash, {t: q for t, q in coins.items() if q > QTY_EPSILON}

    def _held_cash(self) -> float:
        """The cash resting buys would take."""
        return sum(
            float(r["quantity"]) * float(r["limit_price"]) * (1.0 + float(r["maker_rate"]))
            for r in self._open()
            if r["side"] == "buy"
        )

    def _settle(self) -> None:
        """Look at the resting orders: end the old ones, then fill those the
        quote reached. A quote that cannot be read leaves them as they are."""
        now = self._clock.now()
        waiting: list[Any] = []
        for r in self._open():
            ends = _when(r["expires_at"]) if r["expires_at"] else None
            if ends is not None and now >= ends:
                self._finish(r["client_id"], "expired", ends)
            else:
                waiting.append(r)
        if not waiting:
            return
        quotes = self._venue.quotes(sorted({str(r["ticker"]) for r in waiting}))
        for r in waiting:
            quote = quotes.get(str(r["ticker"]))
            if quote is None or not quote.ask or not quote.bid:
                continue
            limit = float(r["limit_price"])
            if _reached(r["side"], limit, quote.ask, quote.bid):
                fee = float(r["quantity"]) * limit * float(r["maker_rate"])
                self._finish(r["client_id"], "filled", now, price=limit, fee=fee)

    def _finish(
        self,
        client_id: str,
        status: str,
        at: datetime,
        *,
        price: float | None = None,
        fee: float = 0.0,
    ) -> None:
        self._state.execute(
            "UPDATE practice_orders SET status = ?, price = ?, fee = ?, done_at = ?"
            " WHERE client_id = ? AND status = 'open'",
            [status, price, fee, _iso(at), client_id],
        )

    # ---- the exchange's checks -------------------------------------------------------------

    def _quote(self, ticker: str) -> tuple[float, float]:
        quote = self._venue.quotes([ticker]).get(ticker)
        if quote is None or not quote.ask or not quote.bid:
            raise BrokerUnavailableError(f"no live price for {ticker}: practice fills nothing")
        return quote.ask, quote.bid

    @staticmethod
    def _check_size(order: Order, quantity: float, price: float, terms: MarketTerms) -> None:
        if quantity < terms.min_quantity - QTY_EPSILON or quantity <= 0:
            raise OrderRejectedError(
                f"{quantity:g} is below the exchange's smallest amount of {terms.min_quantity:g}"
                f" for {order.ticker}"
            )
        if quantity * price < terms.min_cost - QTY_EPSILON:
            raise OrderRejectedError(
                f"an order worth {quantity * price:.2f} is below the exchange's smallest value"
                f" of {terms.min_cost:g} for {order.ticker}"
            )

    def _check_cover(self, order: Order, quantity: float, price: float, terms: MarketTerms) -> None:
        cash, coins = self._holdings()
        if order.side == "buy":
            free = cash - self._held_cash()
            if quantity * price * (1.0 + terms.taker_fee) > free + 1e-6:
                raise OrderRejectedError("the practice account holds too little cash for this")
            return
        resting = sum(
            float(r["quantity"])
            for r in self._open()
            if r["side"] == "sell" and r["ticker"] == order.ticker
        )
        if quantity > coins.get(order.ticker, 0.0) - resting + QTY_EPSILON:
            raise OrderRejectedError(f"the practice account holds too little {order.ticker}")


def _reached(side: str, limit: float, ask: float, bid: float) -> bool:
    return ask <= limit if side == "buy" else bid >= limit


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat()


def _when(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)
