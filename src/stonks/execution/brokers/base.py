"""Broker-side types shared by every broker adapter.

These are *our* types: adapters translate vendor objects into them so no
vendor SDK type ever crosses the ``execution.brokers`` seam.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from stonks.core.types import Fill, Order, OrderSide, OrderStatus, TimeInForce
from stonks.execution.refusals import RefusalReason

if TYPE_CHECKING:
    from stonks.execution.borrow import BorrowSource

#: Which broker the production tick trades through (``[brokers].kind``).
#: ``ibkr`` is the Interactive Brokers adapter (roadmap 19.2).
BrokerKind = Literal["simulated", "alpaca", "ibkr"]
#: Whose money the default book trades: the in-memory ``simulated`` broker,
#: a broker's ``paper`` account, or a ``live`` (real money) account.
BrokerMode = Literal["simulated", "paper", "live"]
#: The kind of a real-money account (roadmap 19.7).
AccountType = Literal["cash", "margin"]
#: The fine state of an order at a live broker (roadmap 19.1). The ledger's
#: ``OrderStatus`` follows it; the machine is ``execution.order_state``.
OrderState = Literal[
    "pending",
    "submitted",
    "accepted",
    "partially_filled",
    "filled",
    "pending_cancel",
    "cancelled",
    "expired",
    "rejected",
    "unknown",
]
ORDER_STATES: tuple[OrderState, ...] = (
    "pending",
    "submitted",
    "accepted",
    "partially_filled",
    "filled",
    "pending_cancel",
    "cancelled",
    "expired",
    "rejected",
    "unknown",
)


class BrokerError(RuntimeError):
    """A broker call failed after retries (or failed non-retryably)."""


class LiveTradingRefusedError(RuntimeError):
    """A live (real-money) endpoint was requested without ``allow_live=True``."""


class OrderRejectedError(BrokerError):
    """The order was refused: by a pre-trade check before it was sent
    (blocked account, untradable asset, quantity below the broker minimum)
    or by the broker's answer. The message is for the log. ``reason`` names
    why when the adapter knows it, and people read the plain sentence for it
    (``execution.refusals.rejection_words``, REQ-LEAD-BRK-9)."""

    def __init__(self, message: str = "", *, reason: RefusalReason | None = None) -> None:
        self.reason: RefusalReason | None = reason
        super().__init__(message)


class UnsupportedTickerError(OrderRejectedError, ValueError):
    """The ticker cannot be traded through this broker (e.g. non-US listing).
    For an order that is a refusal like any other: nothing was sent."""

    def __init__(self, message: str = "", *, reason: RefusalReason | None = "not_offered") -> None:
        super().__init__(message, reason=reason)


class StageRefusedError(OrderRejectedError, LiveTradingRefusedError):
    """The portfolio's live stage refuses an opening real-money order
    (roadmap 19.9). Raised before anything is sent, so every order path
    records it as rejected, never as an unknown outcome."""


class RouteNotProvenError(OrderRejectedError, LiveTradingRefusedError):
    """The broker's adapter has not passed the broker checks in this version
    (REQ-LEAD-BRK-5). Raised before anything is sent, so the order is
    recorded as rejected with the reason."""


class MarketPausedError(OrderRejectedError):
    """The exchange takes no such order in this market now: it is halted,
    cancel only or in maintenance, or it did not say (REQ-LEAD-COIN-10).
    Nothing reached it, so the same order may go out later under its own
    client id."""


class BrokerUnavailableError(BrokerError):
    """The broker could not be reached (gateway down, link to the broker
    lost, competing session). A short outage: the book skips and alerts,
    and only a repeated outage pauses auto mode (roadmap 19.4)."""


class OrderOutcomeUnknownError(BrokerUnavailableError):
    """A submit whose outcome is not known: the link dropped or timed out
    after the order may have left. The caller marks the order ``unknown``
    (``execution.order_state.mark_unknown``) and sends nothing for it again
    until reconciliation finds it by client id."""

    def __init__(self, client_id: str, message: str) -> None:
        self.client_id = client_id
        super().__init__(message)


@dataclass(frozen=True)
class BrokerAccount:
    """Account-level balances and trading flags, broker-agnostic."""

    cash: float
    equity: float
    buying_power: float
    currency: str
    status: str
    trading_blocked: bool = False
    pattern_day_trader: bool = False

    @property
    def can_trade(self) -> bool:
        return self.status.upper() == "ACTIVE" and not self.trading_blocked


@dataclass(frozen=True)
class MarketClock:
    """Exchange session state; all timestamps are timezone-aware UTC."""

    timestamp: datetime
    is_open: bool
    next_open: datetime
    next_close: datetime


@dataclass(frozen=True)
class BrokerOrderState:
    """The broker's current view of one order, keyed by our ``client_id``.

    ``filled_quantity`` and ``avg_fill_price`` are *cumulative* over the
    order's life, which lets reconciliation derive the not-yet-recorded fill
    delta from what is already in the ``fills`` table, idempotently.
    """

    client_id: str
    broker_order_id: str
    ticker: str
    side: OrderSide
    status: OrderStatus
    quantity: float
    filled_quantity: float
    avg_fill_price: float | None
    updated_at: datetime | None = None
    #: The fine state when the broker reports one (``status`` is the
    #: coarse one every broker gives).
    state: OrderState | None = None
    #: The order's cumulative fee, when the broker reports it with the state.
    fee: float = 0.0
    #: The part of the fee the exchange took in the coin itself, and which
    #: coin (REQ-LEAD-COIN-12). ``fee`` holds its value at the fill price, so
    #: whoever reads only the money is right too.
    fee_units: float = 0.0
    fee_coin: str | None = None
    #: Why the broker rejected the order, in its own words (for the log).
    #: Only read when the order is rejected.
    reason: str | None = None
    #: The same as a :data:`RefusalReason`, when the adapter knows it.
    refusal: RefusalReason | None = None


QTY_EPSILON = 1e-9


def delta_fill(
    state: BrokerOrderState,
    *,
    recorded_quantity: float,
    recorded_notional: float,
    filled_at: datetime,
    fee: float = 0.0,
    fee_units: float = 0.0,
) -> Fill | None:
    """The part of ``state``'s cumulative fill not yet recorded, as a Fill.

    ``recorded_quantity`` / ``recorded_notional`` (sum of qty*price) describe
    what has already been booked for this order. The delta's price is backed
    out of the cumulative average so booked + delta reproduces the broker's
    ``filled_quantity * avg_fill_price`` exactly. Returns ``None`` when there
    is nothing new (or the broker reports less than was booked).
    """
    delta_qty = state.filled_quantity - recorded_quantity
    if delta_qty <= QTY_EPSILON or state.avg_fill_price is None:
        return None
    total_notional = state.filled_quantity * state.avg_fill_price
    price = (total_notional - recorded_notional) / delta_qty
    return Fill(
        order_client_id=state.client_id,
        ticker=state.ticker,
        quantity=delta_qty,
        price=price,
        fee=fee,
        filled_at=filled_at,
        side=state.side,
        fee_units=fee_units,
        fee_coin=state.fee_coin if fee_units > 0 else None,
    )


@runtime_checkable
class OrderStateSource(Protocol):
    """Optional broker capability: look up an order by our client_id.

    Brokers with a persistent order book (Alpaca) implement it so a fresh,
    stateless process can reconcile orders placed by an earlier tick.
    Returns ``None`` when the broker has never seen the client_id.
    """

    def get_order_state(self, client_id: str) -> BrokerOrderState | None: ...


#: Where a broker keeps an order: still working, ended (filled, cancelled,
#: rejected, expired) or only as fills (REQ-LEAD-BRK-4).
LookupPlace = Literal["open", "closed", "fills"]
LOOKUP_PLACES: tuple[LookupPlace, ...] = ("open", "closed", "fills")


@runtime_checkable
class OrderLookupScope(Protocol):
    """Optional capability: the places ``get_order_state`` searches by
    client id. A send with no answer becomes ``unknown``, and reconciliation
    calls it never received only when every place in
    :data:`LOOKUP_PLACES` was searched, by this lookup or by the broker's
    open orders and executions (``execution.reconcile``)."""

    order_lookup_covers: frozenset[LookupPlace]


@runtime_checkable
class OrderCanceller(Protocol):
    """Optional broker capability: cancel a working order by our client_id.

    Returns ``False`` when there is nothing to cancel (unknown or already
    terminal). The kill switch uses it (``execution.cancel``) so orders a
    tick queued at the broker don't fill after trading was stopped."""

    def cancel_order(self, client_id: str) -> bool: ...


#: What an exchange takes in one market now. ``open``: every order.
#: ``limit_only``: no market order. ``sell_only``: no buy. The others take
#: no new order: ``post_only`` wants orders that only ever rest, which
#: Stonks does not send, and ``unread`` means the exchange did not say.
MarketStatus = Literal[
    "open",
    "limit_only",
    "sell_only",
    "post_only",
    "cancel_only",
    "maintenance",
    "halted",
    "unread",
]
_PAUSED_REASONS: Mapping[MarketStatus, RefusalReason] = {
    "limit_only": "market_limit_only",
    "sell_only": "market_sells_only",
    "maintenance": "market_maintenance",
    "unread": "market_unread",
}


@dataclass(frozen=True)
class MarketState:
    """What the exchange says about one market (REQ-LEAD-COIN-10)."""

    ticker: str
    status: MarketStatus

    def refuses(self, side: str, order_type: str) -> RefusalReason | None:
        """Why such an order cannot go out now, or ``None``."""
        if self.status == "open":
            return None
        if self.status == "limit_only" and order_type == "limit":
            return None
        if self.status == "sell_only" and side == "sell":
            return None
        return _PAUSED_REASONS.get(self.status, "market_paused")


@runtime_checkable
class MarketStateSource(Protocol):
    """Optional capability: the broker says what each market takes now. The
    submit job asks before it sends and holds the tickets of a paused
    market. A ticker left out of the answer trades as usual."""

    def market_states(self, tickers: Sequence[str]) -> Mapping[str, MarketState]: ...


def refuse_paused(broker: MarketStateSource, order: Order) -> None:
    """Raise :class:`MarketPausedError` when the order's market takes no
    such order now."""
    state = broker.market_states([order.ticker]).get(order.ticker)
    reason = state.refuses(order.side, order.order_type) if state is not None else None
    if state is not None and reason is not None:
        raise MarketPausedError(f"the market of {order.ticker} is {state.status}", reason=reason)


@runtime_checkable
class DefaultTimeInForce(Protocol):
    """Optional capability: what an order of ``ticker`` that names no time
    in force goes out with (IBKR: the opening auction, or a day order).
    ``algo`` is the execution algo it is worked with, if any. A broker
    without it sends day orders."""

    def default_time_in_force(
        self, ticker: str, order_type: str, algo: str | None = None
    ) -> TimeInForce: ...


@runtime_checkable
class NativeAlgoBroker(Protocol):
    """Optional capability (roadmap 23.16): the execution algos the broker
    runs itself (IBKR: Adaptive, VWAP, TWAP). An order with one of them goes
    out as one order; any other sliceable algo is sent as child slices by
    Stonks (``execution.algos.slicer``)."""

    native_algos: frozenset[str]


@runtime_checkable
class MarketOrdersOnly(Protocol):
    """Optional capability: the broker rests no limit or stop order (eToro's
    public API). The price band then keeps orders market and drops an
    opening order whose price left the band since the decision instead of
    setting a limit (REQ-PORT-PRE-4)."""

    market_orders_only: bool


@dataclass(frozen=True)
class StopSupport:
    """Whether a broker can hold a protective stop, in its own words
    (REQ-EXEC-DOWN-10). An adapter keeps it on the class, so the going-live
    check reads it without opening the broker."""

    #: The broker's name as people read it.
    broker: str
    holds: bool
    #: Why it cannot, in plain words that finish the sentence "Stonks
    #: cannot place a protective stop at <broker>: ...". Empty when it can.
    why_not: str = ""

    def __post_init__(self) -> None:
        if not self.holds and not self.why_not:
            raise ValueError(f"say why {self.broker} cannot hold a protective stop")

    @property
    def sentence(self) -> str | None:
        """Why no stop waits at this broker (``None``: one can)."""
        if self.holds:
            return None
        return f"Stonks cannot place a protective stop at {self.broker}: {self.why_not}"


@runtime_checkable
class ProtectiveStopHolder(Protocol):
    """Optional capability: the broker says whether a good till cancelled
    stop order can wait there while Stonks is off. Every broker that trades
    a real account says it. The simulated book does not: it keeps its stops
    in the ledger."""

    stop_support: StopSupport | None


def stop_support_of(broker: object) -> StopSupport | None:
    """What ``broker`` says about protective stops (``None``: nothing).
    Real money never takes silence for a yes."""
    return broker.stop_support if isinstance(broker, ProtectiveStopHolder) else None


def refuses_stops(broker: object) -> StopSupport | None:
    """The broker's word when it says it cannot hold a stop, else ``None``.
    Nothing sends it one then."""
    said = stop_support_of(broker)
    return None if said is None or said.holds else said


# ---- live broker capabilities (roadmap 19.1) -------------------------------------


@dataclass(frozen=True)
class LiveAccountState:
    """A real account's balances as the broker reports them. The broker is
    the source of truth for cash, settled cash, buying power and day trades
    remaining; our own counters only explain a refusal early."""

    #: Net liquidation value.
    equity: float
    #: Total cash in the base currency.
    cash: float
    settled_cash: float
    available_funds: float
    buying_power: float
    #: The account's base currency.
    currency: str
    account_type: AccountType
    excess_liquidity: float | None = None
    #: US margin accounts under the pattern day trader rule.
    day_trades_remaining: int | None = None
    initial_margin: float = 0.0
    maintenance_margin: float = 0.0
    #: Cash per currency (an EU or UK account often holds USD too).
    cash_by_currency: Mapping[str, float] = field(default_factory=dict[str, float])
    #: The broker's account id (never logged or labelled in metrics).
    account_id: str | None = None
    #: The account type the broker itself reports (``None``: it did not
    #: say). ``account_type`` is the one the adapter was set up with. A
    #: margin profile needs the broker to report ``margin`` (roadmap 19.13).
    reported_type: AccountType | None = None

    @property
    def cushion(self) -> float | None:
        """Excess liquidity over equity: how far the account is from a
        margin call (0 or less: the broker may liquidate). ``None`` when
        either is unknown."""
        if self.equity <= 0:
            return None
        excess = self.excess_liquidity
        if excess is None:
            if self.maintenance_margin <= 0:
                return None
            excess = self.equity - self.maintenance_margin
        return excess / self.equity

    def cash_in(self, currency: str) -> float:
        """Cash held in ``currency``: the per-currency ledger when the broker
        sent one, else ``cash`` for the base currency and 0 otherwise."""
        if self.cash_by_currency:
            return float(self.cash_by_currency.get(currency, 0.0))
        return self.cash if currency == self.currency else 0.0


@dataclass(frozen=True)
class MarginPreview:
    """The broker's what-if answer for one order: nothing is transmitted."""

    client_id: str
    initial_margin_change: float
    maintenance_margin_change: float
    equity_with_loan_after: float
    commission: float | None
    commission_currency: str | None = None
    #: The broker refused the order in the preview (its text).
    warning: str | None = None


@dataclass(frozen=True)
class Quote:
    """A market data snapshot for one ticker. ``delayed`` is true for a
    delayed feed (no subscription): a price band never treats it as live."""

    ticker: str
    last: float | None
    bid: float | None
    ask: float | None
    as_of: datetime
    delayed: bool

    @property
    def mid(self) -> float | None:
        if self.bid is None or self.ask is None or self.bid <= 0 or self.ask <= 0:
            return None
        return (self.bid + self.ask) / 2.0

    @property
    def reference(self) -> float | None:
        """The last trade, else the mid, else ``None``."""
        if self.last is not None and self.last > 0:
            return self.last
        return self.mid


@dataclass(frozen=True)
class Execution:
    """One broker execution, keyed by the broker's execution id. The
    commission arrives later at some brokers, so it may be ``None`` first
    and booked onto the fill when it comes."""

    broker_exec_id: str
    #: Our client id (the broker's order reference mapped back).
    client_id: str
    ticker: str
    side: OrderSide
    quantity: float
    price: float
    executed_at: datetime
    commission: float | None = None
    commission_currency: str | None = None

    def to_fill(self) -> Fill:
        return Fill(
            order_client_id=self.client_id,
            ticker=self.ticker,
            quantity=self.quantity,
            price=self.price,
            fee=self.commission or 0.0,
            filled_at=self.executed_at,
            side=self.side,
            broker_exec_id=self.broker_exec_id,
            fee_currency=self.commission_currency,
        )


@runtime_checkable
class GlobalCanceller(Protocol):
    """Optional capability: cancel every working order in the account,
    including ones placed by hand (the kill switch in stop-all mode).
    Returns how many cancels were requested."""

    def cancel_all(self) -> int: ...


@runtime_checkable
class AccountReader(Protocol):
    """Optional capability: the account's live balances."""

    def fetch_account(self) -> LiveAccountState: ...


@runtime_checkable
class MarginPreviewer(Protocol):
    """Optional capability: a what-if preview of an order. A preview that
    fails or times out must never let a buy through."""

    def what_if(self, order: Order) -> MarginPreview: ...


@runtime_checkable
class ExecutionSource(Protocol):
    """Optional capability: executions (with commissions when known) since
    ``since``. Reconciliation books one fill per execution id."""

    def executions(self, since: datetime) -> Sequence[Execution]: ...


@runtime_checkable
class PastExecutionSource(Protocol):
    """Optional capability: the executions of ``client_ids`` from the
    broker's official record, for days its live session no longer reports
    (IBKR keeps about one). Empty when no such record is set up. The caller
    sets each execution's ticker from its own order row."""

    def past_executions(self, client_ids: Sequence[str]) -> Sequence[Execution]: ...


@runtime_checkable
class QuoteSource(Protocol):
    """Optional capability: market data snapshots for a few tickers. A
    ticker with no data is left out of the answer."""

    def quotes(self, tickers: Sequence[str]) -> Mapping[str, Quote]: ...


#: Most price levels a side that a book is read to, and most books read at
#: once: a broker counts market depth against a small allowance (IBKR: three).
MAX_DEPTH_LEVELS = 10
MAX_DEPTH_TICKERS = 3


@dataclass(frozen=True)
class BookLevel:
    price: float
    size: float


@dataclass(frozen=True)
class OrderBook:
    """The orders waiting at a market, the best price of each side first."""

    ticker: str
    bids: tuple[BookLevel, ...]
    asks: tuple[BookLevel, ...]
    #: When the broker last changed it.
    as_of: datetime


@runtime_checkable
class DepthSource(Protocol):
    """Optional capability: market depth from the login the broker trades
    with (REQ-LEAD-TICK-5). At most :data:`MAX_DEPTH_TICKERS` books are open
    at once and at most :data:`MAX_DEPTH_LEVELS` levels a side come back. A
    ticker the login has no depth for is left out of the answer."""

    def depth(self, tickers: Sequence[str]) -> Mapping[str, OrderBook]: ...


@runtime_checkable
class BorrowLocator(Protocol):
    """Optional capability: the broker's own borrow answer for short sales
    (roadmap 19.14). ``fees`` quotes the fee when the broker knows only
    whether a name can be borrowed (the lake's ``borrow_rates``, say).
    ``None``: this account cannot short."""

    def borrow_source(self, fees: BorrowSource | None = None) -> BorrowSource | None: ...


@dataclass(frozen=True)
class BrokerOpenOrder:
    """A working order in the broker account, ours or placed by hand
    (roadmap 19.5). ``client_id`` is ``None`` when the order carries no
    reference of ours: the owner placed it in TWS or the mobile app."""

    broker_order_id: str
    client_id: str | None
    ticker: str
    side: OrderSide
    quantity: float
    filled_quantity: float = 0.0
    state: OrderState | None = None


@runtime_checkable
class OpenOrderSource(Protocol):
    """Optional capability: every working order in the account, including
    hand-placed ones. Reconciliation compares them with the ledger."""

    def open_orders(self) -> Sequence[BrokerOpenOrder]: ...


@runtime_checkable
class BatchFunder(Protocol):
    """Optional capability: make the money for a batch of buys ready in one
    step, so a plan date converts at most once per currency for all its
    buys (REQ-LEAD-COST-3). ``group_id`` names the batch (a plan and its
    due date): the same batch sent again never converts twice. Raises
    ``OrderRejectedError`` when the money cannot be made ready."""

    def prefund(self, orders: Sequence[Order], group_id: str) -> None: ...


@dataclass(frozen=True)
class PlanInstrument:
    """What a plan may do with one instrument (REQ-LEAD-BUY-8)."""

    allowed: bool
    #: True only where the client owns part of the real share.
    fractional_share: bool
    #: Why it is refused, in plain words (``None`` when allowed).
    reason: str | None


@runtime_checkable
class PlanInstrumentSource(Protocol):
    """Optional capability: which instruments a plan may hold here. A
    broker that also sells derivatives on a share answers it, so a plan
    never holds one."""

    def plan_instruments(self, tickers: Sequence[str]) -> Mapping[str, PlanInstrument]: ...


#: Capability name per protocol, for logs, health and the console.
CAPABILITIES: tuple[tuple[str, type], ...] = (
    ("order_state", OrderStateSource),
    ("cancel", OrderCanceller),
    ("global_cancel", GlobalCanceller),
    ("account", AccountReader),
    ("what_if", MarginPreviewer),
    ("executions", ExecutionSource),
    ("quotes", QuoteSource),
    ("depth", DepthSource),
    ("open_orders", OpenOrderSource),
    ("borrow", BorrowLocator),
    ("prefund", BatchFunder),
    ("plan_instruments", PlanInstrumentSource),
)


def broker_capabilities(broker: object) -> frozenset[str]:
    """The optional capabilities ``broker`` implements, by name. ``stops``
    is one it has to say yes to: every live broker answers the question."""
    have = {name for name, proto in CAPABILITIES if isinstance(broker, proto)}
    said = stop_support_of(broker)
    if said is not None and said.holds:
        have.add("stops")
    return frozenset(have)


def ensure_broker_ready(broker: object | None) -> None:
    """Connect a broker that connects on first use (IBKR's ``ensure_ready``),
    so a gateway that is down raises here, once, and not again for every
    order. A broker without the check is taken as ready."""
    check = getattr(broker, "ensure_ready", None)
    if callable(check):
        check()


def close_broker(broker: object | None) -> None:
    """Close a broker built for one request (its gateway session, say).
    A broker without ``close`` has nothing to release. Never raises: the
    request's outcome matters more than the close."""
    close = getattr(broker, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception as exc:
        from stonks.logging import get_logger

        get_logger("stonks.execution.brokers").warning("broker.close_failed", error=str(exc))
