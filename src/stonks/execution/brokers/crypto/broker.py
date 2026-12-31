"""The ``Broker`` of an account at a crypto exchange.

One class for every exchange (REQ-LEAD-COIN-5). What it does, and refuses:

- **Spot only.** An order buys or sells coins the account pays for or
  holds. There is no leverage, no short sale and no derivative: the order
  fields a profile lists have no room for them.
- **Market and limit orders**, in the account's own quote currency.
- **Idempotent by client id.** The exchange's order reference is a fixed
  UUID made from our client id, so a fresh process finds the order again. An
  order the exchange already knows is not sent twice.
- **A lost answer is not a refusal.** It raises
  ``OrderOutcomeUnknownError``, and reconciliation finds the order by its
  reference.
- **Two stops.** :meth:`refuse_opens` stops buys while sells go out (the
  exchange left the register, P28). :meth:`refuse_orders` stops every new
  order (the key can withdraw money). Cancels always go out.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR
from typing import TYPE_CHECKING, Any

from stonks.connections.base import ProviderAuthError, ProviderError, ProviderUnavailable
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
    MarketPausedError,
    MarketState,
    OrderOutcomeUnknownError,
    OrderRejectedError,
    OrderState,
    Quote,
    StopSupport,
    UnsupportedTickerError,
    refuse_paused,
)
from stonks.execution.brokers.crypto.account import CryptoAccount
from stonks.execution.brokers.crypto.library import LibraryClient, MarketPaused, OutcomeUnknown
from stonks.execution.brokers.crypto.profiles.base import ExchangeProfile
from stonks.execution.brokers.crypto.symbols import market_of, ticker_of
from stonks.execution.brokers.practice import MarketTerms, exchange_lots, on_steps
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.portfolio.lots import InstrumentLot

_log = get_logger("stonks.execution.brokers.crypto")

#: The order types Stonks sends to an exchange.
ORDER_TYPES: tuple[str, ...] = ("market", "limit")
#: How long an order for the day rests. Coins trade around the clock.
DAY = timedelta(hours=24)
#: How long one reading of a market's state is used for the next orders of
#: the same pass (REQ-LEAD-COIN-10).
MARKET_STATE_AGE = timedelta(seconds=30)

_COARSE: dict[OrderState, str] = {
    "accepted": "pending",
    "partially_filled": "partially_filled",
    "filled": "filled",
    "cancelled": "cancelled",
    "expired": "cancelled",
    "rejected": "rejected",
}


def crypto_stop_support(profile: ExchangeProfile | type[ExchangeProfile]) -> StopSupport:
    """No stop waits at an exchange yet: that comes with REQ-LEAD-COIN-14."""
    return StopSupport(
        profile.display_name,
        holds=False,
        why_not="it sends only market and limit orders there for now",
    )


class CryptoBroker:
    """Trades one exchange account for one portfolio."""

    #: An exchange account holds real money. Where the exchange has no test
    #: account, practice fills inside Stonks instead (``brokers.practice``,
    #: REQ-LEAD-COIN-18).
    real_money = True

    def __init__(
        self,
        account: CryptoAccount,
        *,
        account_id: str,
        state: Any = None,
        clock: Clock = SYSTEM_CLOCK,
    ) -> None:
        self._account = account
        self._client: LibraryClient = account.client
        self._profile = account.client.profile
        self._quote = account.quote
        self.account_id = account_id
        self._state = state
        self._clock = clock
        self._lock = threading.Lock()
        self._sent: set[str] = set()
        self._opens_refused: str | None = None
        self._orders_refused: str | None = None
        self._states: dict[str, tuple[datetime, MarketState]] = {}

    @property
    def stop_support(self) -> StopSupport | None:
        """``ProtectiveStopHolder``: what this exchange says about stops."""
        return crypto_stop_support(self._profile)

    @property
    def order_lookup_covers(self) -> frozenset[LookupPlace]:
        """``OrderLookupScope``: where the exchange looks for our orders."""
        return self._profile.lookup_covers

    def __repr__(self) -> str:
        return f"CryptoBroker(exchange={self._profile.name!r})"

    def refuse_opens(self, reason: str) -> None:
        """Refuse every buy with ``reason``. Sells still go out."""
        self._opens_refused = reason

    def refuse_orders(self, reason: str) -> None:
        """Refuse every new order with ``reason``, sells too."""
        self._orders_refused = reason

    # ---- Broker protocol -----------------------------------------------------------------

    def fetch_portfolio(self) -> Portfolio:
        held = self._read("account", self._account.holdings)
        return Portfolio(
            cash=held.cash,
            positions={
                ticker_of(coin, self._quote): quantity
                for coin, quantity in held.coins.items()
                if quantity > QTY_EPSILON
            },
        )

    def place_order(self, order: Order) -> Fill | None:
        self._check(order)
        with self._lock:
            if order.client_id in self._sent:
                return None  # a repeat is a no-op, as the Broker contract asks
        market = self._market(order.ticker)
        ref = self._profile.order_ref(order.client_id)
        known = self._read("order lookup", lambda: self._profile.find_order(self._client, ref))
        if known is None:
            refuse_paused(self, order)
            self._send(self._to_steps(order, market), market, ref)
        with self._lock:
            self._sent.add(order.client_id)
        return None

    def reconcile(self) -> list[Fill]:
        """Fills come through ``get_order_state`` (the order-state path)."""
        return []

    # ---- capabilities --------------------------------------------------------------------

    def get_order_state(self, client_id: str) -> BrokerOrderState | None:
        found = self._find(client_id)
        if found is None:
            return None
        state = _state_of(found)
        filled = _num(found.get("filled"))
        paid = self._read("order fee", lambda: self._profile.order_fee(self._client, found))
        base = str(found.get("symbol") or "").partition("/")[0]
        return BrokerOrderState(
            client_id=client_id,
            broker_order_id=str(found.get("id") or ""),
            ticker=self._ticker(found.get("symbol")),
            side="sell" if found.get("side") == "sell" else "buy",
            status=_COARSE[state],  # type: ignore[arg-type]
            quantity=_num(found.get("amount")),
            filled_quantity=filled,
            avg_fill_price=_average(found, filled),
            updated_at=_when(found),
            state=state,
            fee=paid.money,
            fee_units=paid.units,
            fee_coin=base if paid.units > 0 else None,
        )

    def cancel_order(self, client_id: str) -> bool:
        found = self._find(client_id)
        if found is None or _state_of(found) not in ("accepted", "partially_filled"):
            return False
        try:
            self._client.write("cancel", "cancel_order", str(found["id"]), found.get("symbol"))
        except ProviderError as exc:
            if exc.status == 404:  # it finished a moment ago
                return False
            raise _broker_error(exc) from None
        _log.info("crypto.cancel", exchange=self._profile.name, client_id=client_id)
        return True

    def open_orders(self) -> Sequence[BrokerOpenOrder]:
        rows = self._read(
            "open orders", lambda: self._client.read("open orders", "fetch_open_orders")
        )
        owners = self._owners()
        return [
            BrokerOpenOrder(
                broker_order_id=str(row.get("id") or ""),
                client_id=owners.get(str(row.get("clientOrderId") or "")),
                ticker=self._ticker(row.get("symbol")),
                side="sell" if row.get("side") == "sell" else "buy",
                quantity=_num(row.get("amount")),
                filled_quantity=_num(row.get("filled")),
                state=_state_of(row),
            )
            for row in rows
        ]

    def fetch_account(self) -> LiveAccountState:
        held = self._read("account", self._account.holdings)
        value = self._read("prices", lambda: self._account.value(held))
        return LiveAccountState(
            equity=held.cash + value,
            cash=held.cash,
            settled_cash=held.cash,
            available_funds=held.free_cash,
            buying_power=held.free_cash,
            currency=self._quote,
            account_type="cash",
            account_id=self.account_id,
        )

    def quotes(self, tickers: Sequence[str]) -> Mapping[str, Quote]:
        wanted: dict[str, str] = {}
        for ticker in tickers:
            try:
                wanted[self._market(ticker)] = ticker
            except OrderRejectedError:
                continue
        found = self._read("prices", lambda: self._account.tickers(list(wanted)))
        now = self._clock.now()
        return {
            wanted[market]: Quote(
                ticker=wanted[market],
                last=_num(row.get("last")) or None,
                bid=_num(row.get("bid")) or None,
                ask=_num(row.get("ask")) or None,
                as_of=now,
                delayed=False,
            )
            for market, row in found.items()
            if market in wanted
        }

    def close(self) -> None:
        self._client.close()

    # ---- the exchange's rules (REQ-LEAD-COIN-10, -11) ------------------------------------

    def market_states(self, tickers: Sequence[str]) -> Mapping[str, MarketState]:
        """What each market takes now. An answer that did not come is
        ``unread``, which holds the order like a pause does."""
        now = self._clock.now()
        fresh = {
            t: seen[1]
            for t in tickers
            if (seen := self._states.get(t)) is not None and now - seen[0] < MARKET_STATE_AGE
        }
        wanted: dict[str, str] = {}
        for ticker in tickers:
            if ticker not in fresh:
                try:
                    wanted[market_of(ticker, self._quote)] = ticker
                except UnsupportedTickerError:
                    continue  # refused by name when the order goes out
        if not wanted:
            return fresh
        try:
            found = self._profile.market_states(self._client, sorted(wanted))
        except ProviderError as exc:
            _log.warning("crypto.market_state_unread", error=str(exc))
            unread = {t: MarketState(t, "unread") for t in wanted.values()}
            return {**fresh, **unread}
        for market, ticker in wanted.items():
            state = MarketState(ticker, found.get(market, "unread"))
            fresh[ticker] = state
            self._states[ticker] = (now, state)
        return fresh

    def lot_specs(self, tickers: Sequence[str]) -> Mapping[str, InstrumentLot]:
        """The exchange's current step and smallest order of each coin."""
        return exchange_lots(self, tickers)

    def _to_steps(self, order: Order, market: str) -> Order:
        """``order`` on the exchange's steps: the size down, a buy's limit
        down and a sale's up, so rounding never buys more or pays more. One
        below the smallest order is refused here, before anything is sent."""
        found = self._read("markets", lambda: self._client.terms(market))
        quantity, limit = order.quantity, order.limit_price
        if found["quantity_step"]:
            quantity = on_steps(quantity, found["quantity_step"], ROUND_FLOOR)
        if limit is not None and found["price_step"]:
            rounding = ROUND_FLOOR if order.side == "buy" else ROUND_CEILING
            limit = on_steps(limit, found["price_step"], rounding)
        coin, name = order.ticker, self._profile.display_name
        if quantity <= 0 or quantity < (found["min_quantity"] or 0.0) * (1 - 1e-9):
            raise OrderRejectedError(
                f"the smallest {coin} order at {name} is {found['min_quantity'] or 0:g}",
                reason="too_small",
            )
        if limit is not None and limit <= 0:
            raise OrderRejectedError(f"the limit price of {coin} is below one step at {name}")
        if limit is not None and quantity * limit < (found["min_cost"] or 0.0):
            raise OrderRejectedError(
                f"the smallest {coin} order at {name} is worth {found['min_cost']:g} {self._quote}",
                reason="too_small",
            )
        return replace(order, quantity=quantity, limit_price=limit)

    # ---- practice, the check-only mode and the first orders (REQ-LEAD-COIN-18) -------------

    @property
    def currency(self) -> str:
        return self._quote

    def market_terms(self, ticker: str) -> MarketTerms:
        """The exchange's own minimums, steps and fees. A number it does not
        give raises: a missing fee is never taken for zero."""
        market = self._market(ticker)
        found = self._read("markets", lambda: self._client.terms(market))
        missing = sorted(k for k, v in found.items() if v is None)
        if missing:
            raise BrokerError(
                f"{self._profile.display_name} did not say the {', '.join(missing)} of {ticker}".replace(
                    "_", " "
                )
            )
        return MarketTerms(**found)

    def check_rules(self, order: Order) -> None:
        self._check(order)

    def check_order(self, order: Order) -> None:
        """``order`` in the exchange's check-only mode. The library's door
        refuses the request when it would place a real one."""
        name = self._profile.display_name
        if not self._profile.checks_orders:
            raise OrderRejectedError(f"{name} has no check-only mode")
        self._check(order)
        market = self._market(order.ticker)
        order = self._to_steps(order, market)
        params = {
            "clientOrderId": self._profile.order_ref(order.client_id),
            **self._profile.order_extras,
            **self._lifetime(order),
        }
        try:
            self._client.check_only(
                "order check",
                "create_order",
                market,
                order.order_type,
                order.side,
                order.quantity,
                order.limit_price if order.order_type == "limit" else None,
                params=params,
            )
        except ProviderUnavailable as exc:
            raise BrokerUnavailableError(str(exc)) from None
        except ProviderAuthError as exc:
            raise BrokerError(str(exc)) from None
        except ProviderError as exc:
            raise OrderRejectedError(str(exc)) from None
        _log.info("crypto.order_checked", exchange=self._profile.name, market=market,
                  order_type=order.order_type)  # fmt: skip

    # ---- orders --------------------------------------------------------------------------

    def _check(self, order: Order) -> None:
        name = self._profile.display_name
        if self._orders_refused is not None:
            raise OrderRejectedError(self._orders_refused)
        if not order.client_id:
            raise OrderRejectedError("an order at an exchange needs a client id")
        if order.order_type not in ORDER_TYPES:
            raise OrderRejectedError(
                f"Stonks sends market and limit orders to {name}, not {order.order_type}"
            )
        if order.time_in_force == "opg":
            raise OrderRejectedError("an exchange has no opening auction")
        if order.algo:
            raise OrderRejectedError(f"{name} runs no execution algorithm for Stonks")
        if order.side == "sell" and order.position_effect == "open":
            raise OrderRejectedError("coins are never sold short: an exchange order is spot only")
        if order.side == "buy" and order.position_effect == "close":
            raise OrderRejectedError("there is no short coin position to buy back")
        if order.side == "buy" and self._opens_refused is not None:
            raise OrderRejectedError(self._opens_refused)

    def _send(self, order: Order, market: str, ref: str) -> None:
        params: dict[str, Any] = {
            "clientOrderId": ref,
            **self._profile.order_extras,
            **self._lifetime(order),
        }
        try:
            answer = self._client.write(
                "order",
                "create_order",
                market,
                order.order_type,
                order.side,
                order.quantity,
                order.limit_price if order.order_type == "limit" else None,
                params=params,
            )
        except OutcomeUnknown as exc:
            raise OrderOutcomeUnknownError(order.client_id, str(exc)) from None
        except MarketPaused as exc:  # it said so itself: nothing was placed
            self._states.pop(order.ticker, None)
            raise MarketPausedError(str(exc), reason="market_paused") from None
        except ProviderUnavailable as exc:
            raise BrokerUnavailableError(str(exc)) from None
        except ProviderAuthError as exc:
            raise BrokerError(str(exc)) from None
        except ProviderError as exc:
            raise OrderRejectedError(str(exc)) from None
        _log.info("crypto.order", exchange=self._profile.name, client_id=order.client_id,
                  market=market, side=order.side, order_id=answer.get("id"))  # fmt: skip

    def _lifetime(self, order: Order) -> dict[str, str]:
        """How long the order may rest. An exchange never closes, so an
        order for the day ends 24 hours after it was sent."""
        if order.time_in_force == "ioc":
            return {"timeInForce": "IOC"}
        if order.order_type == "market" or order.time_in_force == "gtc":
            return {}
        ends = self._profile.day_order(self._clock.now() + DAY)
        if ends is None:
            raise OrderRejectedError(
                f"{self._profile.display_name} cannot end a limit order after a day"
            )
        return ends

    def _market(self, ticker: str) -> str:
        try:
            market = market_of(ticker, self._quote)
        except UnsupportedTickerError as exc:
            raise OrderRejectedError(str(exc)) from None
        listed = self._read("markets", self._client.markets)
        if market not in listed:
            raise OrderRejectedError(
                f"{self._profile.display_name} has no market for {ticker} in {self._quote}"
            )
        return market

    def _find(self, client_id: str) -> dict[str, Any] | None:
        ref = self._profile.order_ref(client_id)
        return self._read("order lookup", lambda: self._profile.find_order(self._client, ref))

    def _ticker(self, market: Any) -> str:
        base, _, quote = str(market or "unknown/").partition("/")
        return ticker_of(base, quote or self._quote)

    def _owners(self) -> dict[str, str]:
        """The exchange's order references -> our client ids, for the orders
        in the ledger that may still work."""
        ids = set(self._sent)
        if self._state is not None:
            try:
                ids |= {
                    row["client_id"]
                    for row in self._state.sql(
                        "SELECT client_id FROM orders WHERE status IN ('pending',"
                        " 'partially_filled')"
                    )
                }
            except Exception as exc:  # the ledger is a hint here
                _log.warning("crypto.ledger_read_failed", error=type(exc).__name__)
        return {self._profile.order_ref(client_id): client_id for client_id in ids}

    @staticmethod
    def _read(op: str, fn: Any) -> Any:
        try:
            return fn()
        except ProviderError as exc:
            raise _broker_error(exc) from None


def _state_of(order: Mapping[str, Any]) -> OrderState:
    status = order.get("status")
    if status == "closed":
        return "filled"
    if status == "canceled":
        return "cancelled"
    if status in ("expired", "rejected"):
        return status
    return "partially_filled" if _num(order.get("filled")) > QTY_EPSILON else "accepted"


def _average(order: Mapping[str, Any], filled: float) -> float | None:
    if filled <= QTY_EPSILON:
        return None
    average = _num(order.get("average"))
    if average > 0:
        return average
    cost = _num(order.get("cost"))
    return cost / filled if cost > 0 else None


def _when(order: Mapping[str, Any]) -> datetime | None:
    stamp = order.get("lastUpdateTimestamp") or order.get("timestamp")
    return datetime.fromtimestamp(float(stamp) / 1000, UTC) if stamp else None


def _num(value: Any) -> float:
    try:
        return float(value) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _broker_error(exc: ProviderError) -> BrokerError:
    if isinstance(exc, ProviderUnavailable) or exc.retryable:
        return BrokerUnavailableError(str(exc))
    return BrokerError(str(exc))


__all__ = ["ORDER_TYPES", "CryptoBroker", "crypto_stop_support"]
