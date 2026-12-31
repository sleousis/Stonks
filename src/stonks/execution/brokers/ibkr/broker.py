"""``IbkrBroker``: Interactive Brokers behind the ``Broker`` seam (roadmap 19.2).

It speaks only to an :class:`~stonks.execution.brokers.ibkr.client.IbClient`
(``IbAsyncClient`` in production, ``FakeIbGateway`` in tests) and returns
only our types. Capabilities: ``Broker``, ``OrderStateSource``,
``OrderCanceller``, ``GlobalCanceller``, ``AccountReader``,
``MarginPreviewer``, ``ExecutionSource``, ``QuoteSource``, ``DepthSource``,
``OpenOrderSource``, ``DefaultTimeInForce``, ``NativeAlgoBroker``
(Adaptive, VWAP and TWAP run by IBKR, roadmap 23.16) and, for options
(roadmap 17.8, off by default), ``OptionBroker`` (``option_broker.py``:
option and combo orders behind the portfolio's options gate, never market
orders).

Safety, in the order every call meets it (:meth:`IbkrBroker.ensure_ready`):

1. connect (the client retries with backoff up to its deadline);
2. refuse while the gateway reports a lost link to IBKR (1100). A
   competing session (10197) is a fault of market data only: reads and
   cancels go on, and a new order goes out once IBKR answers a server time
   read;
3. after every (re)connect, the **account check**: the gateway's managed
   accounts must hold the expected account (or exactly one account when
   none is set), a paper gateway a ``DU`` account and a live gateway a
   ``U`` account. Anything else raises ``LiveTradingRefusedError``;
4. calls that change orders also need ``allow_live`` on a live gateway;
5. an order that may open a position at a live gateway also needs the
   portfolio's live stage (``stage_lookup``) at ``live_small`` or higher
   (roadmap 19.9). Closes (covers of shorts too) and cancels still go out
   at a lower stage, so a demoted book can wind down (P28).

Idempotency: IBKR does not dedupe on ``orderRef``, so :meth:`place_order`
first looks the client id up (open orders, completed orders, executions)
and books what it finds instead of sending again. A submit whose outcome
is unknown (the link dropped, no answer) raises
``OrderOutcomeUnknownError``: the caller marks the order ``unknown`` and
nothing is sent for it until reconciliation finds it. ``place_order``
never returns a fill: fills come from executions (``executions``).

Prices: every price read from IBKR (quotes, fills, average fill prices) is
divided by the contract's price magnifier, and every price sent (limits,
stops, what-if orders) multiplied by it, so Stonks works in the currency's
major unit (pounds, not the pence London quotes in; roadmap 19.16).

Client ids (roadmap 19.17): each process role has its own API client id.
IBKR keeps in sync only the orders a client placed itself, unless it is
the gateway's master client. So a broker that is not the master reads open
orders with ``reqAllOpenOrders`` (``IbClient.all_open_trades``). IBKR lets
only the placing client (or the master) cancel an order: another client's
order is cancelled through a short session under that client's id
(``owner_client``), and fails with ``OrderOwnedElsewhereError`` while
that id is busy (a tick is running). ``cancel_all`` (``reqGlobalCancel``)
works from any client.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from datetime import time as day_time

from stonks.core.clock import SYSTEM_CLOCK, Clock, today
from stonks.core.combos import ComboOrder
from stonks.core.options import is_option_id
from stonks.core.types import Fill, Order, OrderSide, Portfolio, TimeInForce
from stonks.execution.borrow import BorrowSource
from stonks.execution.brokers.base import (
    LOOKUP_PLACES,
    MAX_DEPTH_LEVELS,
    AccountType,
    BookLevel,
    BrokerError,
    BrokerOpenOrder,
    BrokerOrderState,
    BrokerUnavailableError,
    Execution,
    LiveAccountState,
    LiveTradingRefusedError,
    MarginPreview,
    OrderBook,
    OrderOutcomeUnknownError,
    OrderRejectedError,
    OrderState,
    Quote,
    StageRefusedError,
    StopSupport,
    UnsupportedTickerError,
)
from stonks.execution.brokers.ibkr import fx_broker, option_broker
from stonks.execution.brokers.ibkr import options as option_orders
from stonks.execution.brokers.ibkr.client import (
    IbAccountValue,
    IbApiError,
    IbClient,
    IbContract,
    IbDepth,
    IbDepthClient,
    IbExecution,
    IbOptionEvent,
    IbOrderRequest,
    IbTrade,
)
from stonks.execution.brokers.ibkr.contracts import (
    ContractResolver,
    ticker_for_contract,
    to_major,
)
from stonks.execution.brokers.ibkr.errors import (
    OrderOwnedElsewhereError,
    classify,
    refusal_reason,
    refuses_auction,
    to_broker_error,
)
from stonks.execution.brokers.ibkr.orders import broker_ref, default_time_in_force, to_ib_order
from stonks.execution.brokers.ibkr.session import priority_lane
from stonks.execution.brokers.ibkr.settings import GatewayMode, IbkrOrderSettings
from stonks.execution.brokers.ibkr.status import ibkr_state
from stonks.execution.drift import BrokerStatement
from stonks.execution.fx_conversion import FxFunding
from stonks.execution.order_state import TERMINAL, ledger_status
from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.logging import get_logger
from stonks.options.chain import OptionQuote
from stonks.options.live.events import OptionEvent
from stonks.options.live.gate import OptionsGate
from stonks.production.live.stage_guard import ensure_stage_allows, read_only_refusal

_log = get_logger("stonks.execution.brokers.ibkr")


_TIF_BACK: dict[str, TimeInForce] = {"DAY": "day", "GTC": "gtc", "OPG": "opg", "IOC": "ioc"}
#: A what-if or snapshot value IBKR sends for "not set".
_UNSET_LIMIT = 1e300

LoginFault = str  # ``login_refused``, ``wrong_account`` or ``competing_session``


@dataclass(frozen=True)
class LoginCheck:
    """What :meth:`IbkrBroker.login_check` found (the health probe's answer)."""

    connected: bool
    detail: str
    account_id: str | None = None
    server_time: datetime | None = None
    #: A real fault that pauses auto at once, else ``None``.
    fault: LoginFault | None = None

    @property
    def ok(self) -> bool:
        return self.connected and self.fault is None


class _AuctionRefusedError(Exception):
    """A paper gateway refused an opening-auction order (internal)."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


#: When an execution known only by its trade day counts as done.
_END_OF_DAY = day_time(23, 0)

_COMPETING = (
    "IBKR reports a competing session (10197): someone logged in with the gateway's username "
    "elsewhere. Use a separate username for the API"
)


class IbkrBroker:
    #: The execution algos IBKR runs itself (roadmap 23.16,
    #: ``NativeAlgoBroker``): the order goes out with ``algoStrategy``.
    native_algos: frozenset[str] = frozenset({"adaptive", "twap", "vwap"})
    #: The API takes whole shares only from retail clients, so a fraction
    #: held here was bought outside Stonks (REQ-LEAD-BUY-10).
    whole_shares_only: bool = True
    #: ``ProtectiveStopHolder``: a ``gtc`` stop order waits at IBKR.
    stop_support = StopSupport("Interactive Brokers", holds=True)
    #: ``OrderLookupScope``: ``get_order_state`` reads the open and the
    #: completed orders and the session's executions (REQ-LEAD-BRK-4).
    order_lookup_covers = frozenset(LOOKUP_PLACES)

    def __init__(
        self,
        client: IbClient,
        *,
        mode: GatewayMode,
        account_id: str | None = None,
        allow_live: bool = False,
        resolver: ContractResolver | None = None,
        order_settings: IbkrOrderSettings | None = None,
        account_type: AccountType = "cash",
        allow_short: bool = False,
        borrow: BorrowSource | None = None,
        ref_lookup: Callable[[str], str | None] | None = None,
        stage_lookup: Callable[[], str | None] | None = None,
        intraday: bool = False,
        clock: Clock = SYSTEM_CLOCK,
        client_id: int | None = None,
        master_client_id: int | None = None,
        owner_client: Callable[[int], IbClient | None] | None = None,
        portfolios: Sequence[str] = (),
        options_gate: OptionsGate | None = None,
        option_event_reader: Callable[[], Sequence[IbOptionEvent]] | None = None,
        statement_reader: Callable[[], Sequence[BrokerStatement]] | None = None,
        on_auction_fallback: Callable[[Order, str], object] | None = None,
        fx_funding: FxFunding | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client = client
        #: Converts the money for a buy in another currency than the base
        #: just before it goes out (``fx_policy = convert``,
        #: REQ-EXEC-SAFE-16, ``fx_broker.py``). ``None``: no conversion.
        self.fx_funding = fx_funding
        #: Foreign cash left for this session's buys, per currency.
        self.fx_cash: dict[str, float] = {}
        self.sleep = sleep
        #: Told when a paper gateway refused an opening-auction order and
        #: it went out as a day order instead (REQ-EXEC-BRK-19).
        self._on_auction_fallback = on_auction_fallback
        #: The portfolio's live options gate (roadmap 17.8). ``None``: no
        #: option order may open through this broker.
        self.options_gate = options_gate
        #: Extra option events (the Flex statement's assignments, exercises
        #: and expiries) next to what the client reports itself.
        self.option_event_reader = option_event_reader
        #: IBKR's official statements (Flex), for executions older than the
        #: session keeps. ``None``: not set up.
        self.statement_reader = statement_reader
        #: orderRef -> leg conIds of a combo (BAG) order, and refs known not
        #: to be combos.
        self.bag_legs: dict[str, tuple[int, ...]] = {}
        self.not_bags: set[str] = set()
        #: This session's API client id and the gateway's master client id.
        #: Unknown (``None``) counts as the master: the client's own view is
        #: taken as every order.
        self.client_id = client_id
        self.master_client_id = master_client_id
        #: A fresh, unconnected client under another Stonks client id, to
        #: cancel an order that id placed (``None``: not a Stonks id).
        self._owner_client = owner_client
        #: The portfolios the gateway serves (``[brokers.ibkr.gateways]``).
        self.portfolios: tuple[str, ...] = tuple(portfolios)
        self.mode: GatewayMode = mode
        self.expected_account = account_id
        self.allow_live = allow_live
        self.resolver = resolver or ContractResolver(client, clock=clock)
        self.order_settings = order_settings or IbkrOrderSettings()
        self.account_type: AccountType = account_type
        self.allow_short = allow_short
        #: Answers the locate before an opening sell (``IbkrBorrowSource``).
        #: Without one, a short sale is refused.
        self.borrow = borrow
        self.clock = clock
        #: orderRef -> client id, for references this process sent. A hashed
        #: reference from an earlier process is looked up through
        #: ``ref_lookup`` (``orders.broker_ref``).
        self._refs: dict[str, str] = {}
        self._ref_lookup = ref_lookup
        #: The live stage of the portfolio this broker trades, read at each
        #: opening order (``None``: unknown, so a live gateway opens nothing).
        self._stage_lookup = stage_lookup
        #: An intraday book: every order goes out as a day order (21.2.3).
        self.intraday = intraday
        self._account: str | None = None
        self._checked_connects = -1
        self._seen_execs: set[str] = set()
        #: orderRefs this process asked IBKR to cancel (a cancel we sent
        #: is never an expiry, even when IBKR names no origin)
        self._cancels_sent: set[str] = set()
        self._closers: list[Callable[[], object]] = []

    def on_close(self, fn: Callable[[], object]) -> None:
        """Run ``fn`` when the broker closes (a state DB it owns, say)."""
        self._closers.append(fn)

    def close(self) -> None:
        """Close the gateway session and anything the broker owns."""
        close = getattr(self.client, "close", None)
        try:
            if callable(close):
                close()
        finally:
            for fn in reversed(self._closers):
                fn()
            self._closers.clear()

    # ---- readiness and the account safety check ---------------------------------------

    @property
    def account_id(self) -> str:
        """The checked account (connects and checks on first use)."""
        self.ensure_ready()
        assert self._account is not None
        return self._account

    @property
    def checked_account(self) -> str | None:
        """The account as last checked, without connecting."""
        return self._account or self.expected_account

    def ensure_ready(self) -> None:
        self._guard("connect", self.client.connect)
        status = self.client.status()
        if not status.link_ok:
            raise BrokerUnavailableError(
                "IB Gateway lost its link to IBKR (1100); waiting for it to come back"
            )
        if status.connects != self._checked_connects or self._account is None:
            self._account = self._check_account()
            self._checked_connects = status.connects

    def _check_account(self) -> str:
        accounts = [a for a in self._guard("managed accounts", self.client.managed_accounts) if a]
        if not accounts:
            raise LiveTradingRefusedError(
                "IB Gateway reports no managed account: the login did not finish"
            )
        if self.expected_account is not None:
            if self.expected_account not in accounts:
                raise LiveTradingRefusedError(
                    "IB Gateway is logged in to another account than the one configured"
                )
            account = self.expected_account
        elif len(accounts) == 1:
            account = accounts[0]
        else:
            raise LiveTradingRefusedError(
                f"IB Gateway manages {len(accounts)} accounts: set the account_id to trade"
            )
        paper = account.upper().startswith("DU")
        if self.mode == "paper" and not paper:
            raise LiveTradingRefusedError(
                "a paper gateway is logged in to a live account: refusing to trade"
            )
        if self.mode == "live" and paper:
            raise LiveTradingRefusedError(
                "a live gateway is logged in to a paper (DU) account: refusing to trade"
            )
        _log.info("ibkr.account_checked", mode=self.mode)
        return account

    def _ensure_may_trade(self) -> str:
        account = self.account_id
        if self.mode == "live" and not self.allow_live:
            raise LiveTradingRefusedError(
                "real-money orders need [brokers.ibkr] allow_live = true and a live stage"
            )
        return account

    def _ensure_may_order(self) -> str:
        """:meth:`_ensure_may_trade` for a new order. After a competing
        session (10197) IBKR must answer once more first: the notice comes
        with a quote and nothing takes it back, so an answer is what says
        the session still works. A cancel never waits for it."""
        account = self._ensure_may_trade()
        if self.client.status().competing:
            try:
                self._guard("server time", self.client.server_time)
            except BrokerError as exc:
                raise BrokerUnavailableError(f"{_COMPETING}. IBKR does not answer: {exc}") from exc
        return account

    @property
    def real_money(self) -> bool:
        """A live gateway trades real money (the stage guard reads it)."""
        return self.mode == "live"

    def _ensure_stage_allows(self, order: Order) -> None:
        """At a live gateway an order that may open needs the portfolio at
        ``live_small`` or higher. A close (a sell that does not open a
        short, or a buy marked as covering one) goes out at any stage. At
        the read-only gateway stage nothing goes out, at a paper gateway
        too (REQ-EXEC-STAGE-14). The one rule for every broker
        (``production.live.stage_guard``)."""
        ensure_stage_allows(order, self._stage_lookup, real_money=self.mode == "live")

    def _ensure_not_read_only(self) -> None:
        """No order of any kind, options too, at the read-only gateway
        stage (REQ-EXEC-STAGE-14). A stage that cannot be read is left to
        the stage rule."""
        if self._stage_lookup is None:
            return
        try:
            stage = self._stage_lookup()
        except Exception:
            return
        reason = read_only_refusal(stage)
        if reason is not None:
            raise StageRefusedError(reason, reason="read_only")

    def login_check(self) -> LoginCheck:
        """Connect, check the account and read the server time. The health
        probe's view; it never raises."""
        try:
            self.ensure_ready()
            competing = self.client.status().competing
            server_time = self._guard("server time", self.client.server_time)
        except LiveTradingRefusedError as exc:
            fault = "login_refused" if "no managed account" in str(exc) else "wrong_account"
            return LoginCheck(connected=False, detail=str(exc), fault=fault)
        except BrokerUnavailableError as exc:
            # down, or up without a usable link to IBKR (1100)
            fault = "competing_session" if self.client.status().competing else None
            return LoginCheck(connected=False, detail=str(exc), fault=fault)
        except BrokerError as exc:
            return LoginCheck(connected=False, detail=str(exc))
        if competing:
            return LoginCheck(connected=False, detail=_COMPETING, fault="competing_session")
        return LoginCheck(
            connected=True,
            detail="logged in",
            account_id=self._account,
            server_time=server_time,
        )

    # ---- Broker ---------------------------------------------------------------------

    def fetch_portfolio(self) -> Portfolio:
        account = self.account_id
        positions: dict[str, float] = {}
        for p in self._guard("positions", lambda: self.client.positions(account)):
            if abs(p.position) < 1e-12 or (p.account and p.account != account):
                continue
            if p.contract.is_currency:
                continue  # currency, not a holding (conversions, REQ-EXEC-SAFE-16)
            ticker = self._ticker_of(p.contract)
            positions[ticker] = positions.get(ticker, 0.0) + p.position
        cash = self.fetch_account().cash
        return Portfolio(cash=cash, positions=positions)

    def prefund(self, orders: Sequence[Order], group_id: str) -> None:
        """Convert once per currency for every buy of ``orders`` before they
        go out (a plan date, REQ-LEAD-COST-3). Nothing happens without the
        portfolio's ``convert`` policy. The same stage and account guards as
        an order come first, so a refused buy never converts."""
        account = self._ensure_may_order()
        self._ensure_not_read_only()
        buys = [o for o in orders if o.side == "buy" and not is_option_id(o.ticker)]
        if self.fx_funding is None or not buys:
            return
        for order in buys:
            self._ensure_stage_allows(order)
        fx_broker.fund_batch(self, buys, group_id, account)

    def broker_ref(self, client_id: str) -> str:
        """The ``orderRef`` sent for ``client_id`` (stored in ``orders.broker_ref``)."""
        return broker_ref(client_id, self.order_settings.order_ref_max_length)

    def default_time_in_force(
        self, ticker: str, order_type: str, algo: str | None = None
    ) -> TimeInForce:
        """What :meth:`place_order` sends for an order with no time in force."""
        day_only = self.intraday or algo is not None or is_option_id(ticker)
        return default_time_in_force(order_type, day_only=day_only, settings=self.order_settings)

    def place_order(self, order: Order) -> None:
        # the lookups a submit needs never wait behind other reads
        with priority_lane():
            self._place(order)

    def _place(self, order: Order) -> None:
        account = self._ensure_may_order()
        self._ensure_not_read_only()
        if is_option_id(order.ticker):
            # options pass their own gate, which knows a close from an open
            self._refs[self.broker_ref(order.client_id)] = order.client_id
            if self.get_order_state(order.client_id) is not None:
                _log.info("ibkr.order.already_at_broker", client_id=order.client_id)
                return
            option_broker.place_option(self, order, account)
            return
        self._ensure_stage_allows(order)
        ref = self.broker_ref(order.client_id)
        self._refs[ref] = order.client_id
        existing = self.get_order_state(order.client_id)
        if existing is not None:
            _log.info("ibkr.order.already_at_broker", client_id=order.client_id)
            return
        if order.side == "sell" and order.position_effect == "open":
            self._check_short(order)
        resolved = self.resolver.resolve(order.ticker)
        if order.side == "buy" and self.fx_funding is not None:
            fx_broker.fund_buy(self, order, resolved.contract.currency, account)
        request = to_ib_order(
            order,
            resolved.spec(),
            account=account,
            settings=self.order_settings,
            price_magnifier=resolved.price_magnifier,
            intraday=self.intraday,
        )
        try:
            self._submit(order, resolved.contract, request)
        except _AuctionRefusedError as refused:
            # REQ-EXEC-BRK-19: IBKR paper does not always take opening-auction
            # orders. A paper gateway sends the order again as a day order
            # and records it, so the broker_paper gate report can say the
            # auction path was not proven. A live gateway never falls back.
            day = replace(request, tif="DAY")
            _log.warning(
                "ibkr.order.auction_fallback", client_id=order.client_id, error=refused.detail
            )
            self._record_auction_fallback(order, refused.detail)
            self._submit(order, resolved.contract, day)
            request = day
        _log.info(
            "ibkr.order.submitted",
            client_id=order.client_id,
            order_type=request.order_type,
            tif=request.tif,
        )
        return

    def _submit(self, order: Order, contract: IbContract, request: IbOrderRequest) -> None:
        try:
            self.client.place_order(contract, request)
        except IbApiError as exc:
            if classify(exc.code) == "duplicate_order_id" and (
                self.get_order_state(order.client_id) is not None
            ):
                _log.warning("ibkr.order.duplicate_id_resolved", client_id=order.client_id)
                return
            if self._may_fall_back(request, exc):
                raise _AuctionRefusedError(f"IBKR {exc.code}: {exc.message}") from exc
            raise to_broker_error(exc, action=f"submit of {order.client_id}") from exc
        except (ConnectionError, TimeoutError) as exc:
            _log.warning("ibkr.order.outcome_unknown", client_id=order.client_id, error=str(exc))
            raise OrderOutcomeUnknownError(
                order.client_id,
                f"submit of {order.client_id} did not finish ({type(exc).__name__}); "
                "reconcile before sending anything for it",
            ) from exc

    def _may_fall_back(self, request: IbOrderRequest, exc: IbApiError) -> bool:
        """A paper gateway refused an opening-auction order for its time in
        force (REQ-EXEC-BRK-19)."""
        return (
            self.mode == "paper"
            and self.order_settings.paper_auction_fallback
            and request.tif == "OPG"
            and refuses_auction(exc)
        )

    def _record_auction_fallback(self, order: Order, detail: str) -> None:
        if self._on_auction_fallback is None:
            return
        try:
            self._on_auction_fallback(order, detail)
        except Exception as exc:  # the record never stops the order (P49)
            _log.warning(
                "ibkr.order.auction_fallback_unrecorded",
                client_id=order.client_id,
                error_type=type(exc).__name__,
            )

    def _check_short(self, order: Order) -> None:
        """An opening sell needs a margin account and a locate: a quote
        that is shortable with enough shares to lend (roadmap 19.3)."""
        if not self.allow_short or self.account_type != "margin":
            raise OrderRejectedError(
                f"short sale of {order.ticker} refused: this IBKR account trades long only",
                reason="short_off",
            )
        if self.borrow is None:
            raise OrderRejectedError(
                f"short sale of {order.ticker} refused: no borrow source to check the locate",
                reason="short_off",
            )
        quote = self.borrow.quote(order.ticker, today(self.clock))
        if quote is None or not quote.shortable:
            raise OrderRejectedError(
                f"short sale of {order.ticker} refused: IBKR has no shares to borrow",
                reason="no_short",
            )
        if quote.available_shares is not None and quote.available_shares < order.quantity:
            raise OrderRejectedError(
                f"short sale of {order.ticker} refused: IBKR can lend "
                f"{quote.available_shares:g} shares, the order needs {order.quantity:g}",
                reason="no_short",
            )

    def reconcile(self) -> list[Fill]:
        """Executions not returned before, as fills (one per execution id)."""
        fills: list[Fill] = []
        for e in self._session_executions():
            if e.broker_exec_id in self._seen_execs:
                continue
            self._seen_execs.add(e.broker_exec_id)
            fills.append(e.to_fill())
        return fills

    # ---- OrderStateSource / OrderCanceller / GlobalCanceller -----------------------------

    def get_order_state(self, client_id: str) -> BrokerOrderState | None:
        self.ensure_ready()
        ref = self.broker_ref(client_id)
        trade = self._find_trade(ref)
        execs = [e for e in self._guard("executions", self.client.executions) if e.order_ref == ref]
        exec_qty = sum(e.shares for e in execs)
        exec_avg = sum(e.shares * e.price for e in execs) / exec_qty if exec_qty > 0 else None
        if exec_avg is not None:
            exec_avg = to_major(exec_avg, self.price_magnifier(execs[0].contract))
        if trade is None:
            if not execs:
                # a leg of a combo lives in its BAG order (roadmap 17.8)
                return option_broker.leg_state(self, client_id)
            # executions but no order record (the gateway forgot it): the
            # order reached IBKR, its final state is for reconciliation
            first = execs[0]
            return BrokerOrderState(
                client_id=client_id,
                broker_order_id=str(first.perm_id),
                ticker=self._ticker_of(first.contract),
                side=_side(first.side),
                status=ledger_status("unknown"),
                quantity=exec_qty,
                filled_quantity=exec_qty,
                avg_fill_price=exec_avg,
                state="unknown",
            )
        filled = max(trade.filled, exec_qty)
        trade_avg = trade.avg_fill_price
        if trade_avg is not None:
            trade_avg = to_major(trade_avg, self.price_magnifier(trade.contract))
        avg = trade_avg if trade.filled >= exec_qty else exec_avg
        state: OrderState = self._state_of(trade, filled)
        return BrokerOrderState(
            client_id=client_id,
            broker_order_id=str(trade.perm_id),
            ticker=self._ticker_of(trade.contract),
            side="buy" if trade.action == "BUY" else "sell",
            status=ledger_status(state),
            quantity=trade.total_quantity,
            filled_quantity=filled,
            avg_fill_price=avg if filled > 0 else None,
            state=state,
            reason=trade.reason,
            refusal=refusal_reason(trade.reason_code),
        )

    def cancel_order(self, client_id: str) -> bool:
        """Cancel our order. No throttle delays it, its own reads of the
        open orders included (REQ-EXEC-BRK-14)."""
        with priority_lane():
            return self._cancel(client_id)

    def _cancel(self, client_id: str) -> bool:
        self._ensure_may_trade()
        ref = self.broker_ref(client_id)
        open_trades = self._open_trades()
        trade = next((t for t in open_trades if t.order_ref == ref), None)
        if trade is None:
            # a combo leg lives in its BAG order: cancelling it cancels the combo
            bag = option_broker.bag_ref(self, client_id)
            trade = next(
                (t for t in open_trades if t.order_ref == bag and t.contract.sec_type == "BAG"),
                None,
            )
            if trade is not None:
                ref = trade.order_ref
        if trade is None:
            return False
        if ibkr_state(trade.status, filled=trade.filled) in TERMINAL:
            return False
        if not self._may_cancel(trade):
            return self._cancel_as_owner(trade, client_id)
        try:
            self.client.cancel_order(trade.order_id)
        except IbApiError as exc:
            if classify(exc.code) == "not_found":
                return False
            raise to_broker_error(exc, action=f"cancel of {client_id}") from exc
        except (ConnectionError, TimeoutError) as exc:
            raise to_broker_error(exc, action=f"cancel of {client_id}") from exc
        self._cancels_sent.add(ref)
        _log.info("ibkr.order.cancel_requested", client_id=client_id)
        return True

    @property
    def is_master(self) -> bool:
        """Whether this session is the gateway's master client (or its
        client id is unknown, as in older wiring)."""
        return self.client_id is None or self.client_id == self.master_client_id

    def _may_cancel(self, trade: IbTrade) -> bool:
        return self.is_master or trade.client_id is None or trade.client_id == self.client_id

    def _cancel_as_owner(self, trade: IbTrade, client_id: str) -> bool:
        """Cancel another client's order in a short session under that
        client's id. While the id is connected elsewhere (the tick is
        running), raise ``OrderOwnedElsewhereError``."""
        owner = trade.client_id
        client = (
            self._owner_client(owner)
            if self._owner_client is not None and owner is not None
            else None
        )
        if client is None:
            raise OrderOwnedElsewhereError(
                f"order {client_id} was placed by API client {owner}, and IBKR lets only that "
                "client cancel it. Cancel it there, or stop everything with the kill switch"
            )
        try:
            client.connect()
            client.cancel_order(trade.order_id)
        except (ConnectionError, TimeoutError) as exc:
            raise OrderOwnedElsewhereError(
                f"order {client_id} was placed by API client {owner}, which is connected now "
                f"(a tick is running?), and IBKR lets only that client cancel it: {exc}"
            ) from exc
        except IbApiError as exc:
            if classify(exc.code) == "not_found":
                return False
            raise to_broker_error(exc, action=f"cancel of {client_id}") from exc
        finally:
            close = getattr(client, "close", None)
            try:
                close() if callable(close) else client.disconnect()
            except Exception as exc:  # the cancel's outcome matters more
                _log.warning("ibkr.owner_session.close_failed", error=str(exc))
        _log.info("ibkr.order.cancel_requested", client_id=client_id, as_client=owner)
        return True

    def cancel_all(self) -> int:
        """Cancel every working order in the account, hand-placed ones and
        other clients' too (the kill switch in stop-all mode). Works from
        any client id. Returns how many were open."""
        with priority_lane():
            self.ensure_ready()
            count = len(self._open_trades())
            self._guard("global cancel", self.client.global_cancel)
        _log.warning("ibkr.orders.global_cancel", open_orders=count)
        return count

    # ---- OpenOrderSource (roadmap 19.5) ------------------------------------------------

    def open_orders(self) -> Sequence[BrokerOpenOrder]:
        """Every working order in the account. One with no ``orderRef`` was
        placed by hand and has no client id."""
        account = self.account_id
        out: list[BrokerOpenOrder] = []
        for t in self._open_trades():
            if t.account and t.account != account:
                continue
            if t.contract.is_currency:
                continue  # a currency conversion, not a ledger order
            state = self._state_of(t, t.filled)
            if state in TERMINAL:
                continue
            if t.order_ref and t.contract.sec_type == "BAG" and t.contract.combo_legs:
                # the ledger holds a combo as its legs (roadmap 17.8)
                combo_id = self._client_id_for(t.order_ref)
                out.extend(option_broker.bag_open_orders(self, t, combo_id, state))
                continue
            out.append(
                BrokerOpenOrder(
                    broker_order_id=str(t.perm_id),
                    client_id=self._client_id_for(t.order_ref) if t.order_ref else None,
                    ticker=self._ticker_of(t.contract),
                    side="buy" if t.action == "BUY" else "sell",
                    quantity=t.total_quantity,
                    filled_quantity=t.filled,
                    state=state,
                )
            )
        return out

    # ---- AccountReader --------------------------------------------------------------

    def fetch_account(self) -> LiveAccountState:
        account = self.account_id
        values = self._guard("account values", lambda: self.client.account_values(account))
        return account_state(values, account_id=account, account_type=self.account_type)

    # ---- MarginPreviewer ------------------------------------------------------------

    def what_if(self, order: Order) -> MarginPreview:
        """IBKR's preview of ``order``. A failure or timeout raises: the
        caller must never let a buy through on it."""
        account = self.account_id
        resolved = self.resolver.resolve(order.ticker)
        if is_option_id(order.ticker):
            request = option_orders.to_ib_option_order(
                order, tick=resolved.min_tick, account=account, settings=self.order_settings
            )
        else:
            request = to_ib_order(
                order,
                resolved.spec(),
                account=account,
                settings=self.order_settings,
                price_magnifier=resolved.price_magnifier,
                intraday=self.intraday,
            )
        answer = self._guard(
            f"what-if of {order.client_id}",
            lambda: self.client.what_if(resolved.contract, request),
        )
        return MarginPreview(
            client_id=order.client_id,
            initial_margin_change=_num(answer.init_margin_change),
            maintenance_margin_change=_num(answer.maint_margin_change),
            equity_with_loan_after=_num(answer.equity_with_loan_after),
            commission=_opt(answer.commission),
            commission_currency=answer.commission_currency or None,
            warning=answer.warning or None,
        )

    # ---- options (roadmap 17.8) -------------------------------------------------------

    def place_combo(self, combo: ComboOrder) -> None:
        """A multi-leg option order as one ``BAG`` (all legs or none)."""
        option_broker.place_combo(self, combo)

    def what_if_combo(self, combo: ComboOrder) -> MarginPreview:
        return option_broker.what_if_combo(self, combo)

    def option_quotes(self, contract_ids: Sequence[str], as_of: date) -> dict[str, OptionQuote]:
        return option_broker.option_quotes(self, contract_ids, as_of)

    def option_chain(
        self, underlying: str, as_of: date, *, max_expiry_days: int, strike_band: float
    ) -> list[OptionQuoteRow]:
        return option_broker.option_chain(
            self, underlying, as_of, max_expiry_days=max_expiry_days, strike_band=strike_band
        )

    def option_events(self) -> list[OptionEvent]:
        return option_broker.option_events(self)

    # The options side (``option_broker.py``) reaches the session through these.

    def guarded[T](self, action: str, fn: Callable[[], T]) -> T:
        """``fn()`` with IBKR's errors mapped onto the broker errors."""
        return self._guard(action, fn)

    def ticker_of(self, contract: IbContract) -> str:
        return self._ticker_of(contract)

    def ensure_may_order(self) -> str:
        """The checked account, when this broker may send a new order."""
        return self._ensure_may_order()

    def find_trade(self, ref: str) -> IbTrade | None:
        return self._find_trade(ref)

    def state_of(self, trade: IbTrade, filled: float) -> OrderState:
        return self._state_of(trade, filled)

    def remember_ref(self, ref: str, client_id: str) -> None:
        """``ref`` was sent for ``client_id`` (a combo's orderRef, say)."""
        self._refs[ref] = client_id

    def note_cancel(self, ref: str) -> None:
        """This broker asked IBKR to cancel ``ref``."""
        self._cancels_sent.add(ref)

    # ---- ExecutionSource ------------------------------------------------------------

    def executions(self, since: datetime) -> Sequence[Execution]:
        return [e for e in self._session_executions() if e.executed_at >= since]

    def past_executions(self, client_ids: Sequence[str]) -> Sequence[Execution]:
        """The Flex statement's executions of ``client_ids``, or none when
        Flex is not set up. The statement gives a day, not a time, so each
        one is dated at the end of its trade day: after an entry of the
        same day. The price is the trade's cash per share, in the
        currency's major unit."""
        if self.statement_reader is None:
            return []
        wanted = {self.broker_ref(c): c for c in client_ids}
        account = self.account_id
        out: list[Execution] = []
        for s in self.statement_reader():
            if s.account_id and s.account_id != account:
                continue
            for e in s.executions:
                client_id = wanted.get(e.order_ref or "")
                if client_id is None or e.trade_date is None or not e.quantity or not e.cash:
                    continue
                out.append(
                    Execution(
                        broker_exec_id=e.exec_id,
                        client_id=client_id,
                        ticker=e.symbol,
                        side="buy" if e.quantity > 0 else "sell",
                        quantity=abs(e.quantity),
                        price=abs(e.cash / e.quantity),
                        executed_at=datetime.combine(e.trade_date, _END_OF_DAY, UTC),
                        commission=e.commission,
                        commission_currency=e.commission_currency,
                    )
                )
        return out

    # ---- BorrowLocator --------------------------------------------------------------

    def borrow_source(self, fees: BorrowSource | None = None) -> BorrowSource | None:
        """IBKR's locate (``IbkrBorrowSource``) with ``fees`` for the fee,
        the same source this broker checks before a short sale. ``None`` on
        an account that cannot short (roadmap 19.14)."""
        if not self.allow_short:
            return None
        from stonks.execution.brokers.ibkr.borrow import IbkrBorrowSource

        current = self.borrow
        if current is None:
            self.borrow = IbkrBorrowSource(self, fees=fees)
        elif isinstance(current, IbkrBorrowSource) and current.fees is None:
            current.fees = fees
        return self.borrow

    # ---- QuoteSource ----------------------------------------------------------------

    def quotes(self, tickers: Sequence[str]) -> Mapping[str, Quote]:
        self.ensure_ready()
        contracts: dict[int, str] = {}
        magnifiers: dict[int, int] = {}
        wanted: list[IbContract] = []
        for ticker in tickers:
            try:
                resolved = self.resolver.resolve(ticker)
            except UnsupportedTickerError as exc:
                _log.warning("ibkr.quote.unsupported", ticker=ticker, error=str(exc))
                continue
            contracts[resolved.con_id] = ticker
            magnifiers[resolved.con_id] = resolved.price_magnifier
            wanted.append(resolved.contract)
        if not wanted:
            return {}
        try:
            snaps = self.client.snapshots(wanted)
        except IbApiError as exc:
            if classify(exc.code) == "no_market_data":
                _log.warning("ibkr.quote.no_subscription", code=exc.code)
                return {}
            raise to_broker_error(exc, action="quotes") from exc
        except (ConnectionError, TimeoutError) as exc:
            raise to_broker_error(exc, action="quotes") from exc
        out: dict[str, Quote] = {}
        for s in snaps:
            ticker = contracts.get(s.con_id)
            last, bid, ask = _opt_price(s.last), _opt_price(s.bid), _opt_price(s.ask)
            if ticker is None or (last is None and bid is None and ask is None):
                continue
            mag = magnifiers.get(s.con_id, 1)
            last, bid, ask = (None if p is None else to_major(p, mag) for p in (last, bid, ask))
            out[ticker] = Quote(
                ticker=ticker,
                last=last,
                bid=bid,
                ask=ask,
                as_of=s.time,
                delayed=s.market_data_type in (3, 4),
            )
        return out

    # ---- DepthSource ----------------------------------------------------------------

    def depth(self, tickers: Sequence[str]) -> Mapping[str, OrderBook]:
        """The order books of ``tickers`` from this login's market depth
        (REQ-LEAD-TICK-5). No subscription for it is not an error: the
        ticker is left out."""
        if not isinstance(self.client, IbDepthClient):
            return {}
        self.ensure_ready()
        found: dict[str, OrderBook] = {}
        for ticker in tickers:
            try:
                resolved = self.resolver.resolve(ticker)
                answers = self.client.depth([resolved.contract], MAX_DEPTH_LEVELS)
            except UnsupportedTickerError as exc:
                _log.warning("ibkr.depth.unsupported", ticker=ticker, error=str(exc))
                continue
            except IbApiError as exc:
                if classify(exc.code) != "no_market_data":
                    raise to_broker_error(exc, action="market depth") from exc
                _log.info("ibkr.depth.no_subscription", ticker=ticker, code=exc.code)
                continue
            except (ConnectionError, TimeoutError) as exc:
                raise to_broker_error(exc, action="market depth") from exc
            for answer in answers:
                if answer.con_id == resolved.con_id and answer.bids and answer.asks:
                    found[ticker] = _book(ticker, answer, resolved.price_magnifier)
        return found

    def halted(self, tickers: Sequence[str]) -> Mapping[str, float | None]:
        """IBKR's halted tick per ticker (0 trading, 1 halted, 2 a LULD
        pause; ``None`` when IBKR sent none), for the engine's halt feed
        (ADV8). Tickers IBKR cannot name are left out."""
        self.ensure_ready()
        contracts: dict[int, str] = {}
        wanted: list[IbContract] = []
        for ticker in tickers:
            try:
                resolved = self.resolver.resolve(ticker)
            except UnsupportedTickerError:
                continue
            contracts[resolved.con_id] = ticker
            wanted.append(resolved.contract)
        if not wanted:
            return {}
        snaps = self._guard("halt status", lambda: self.client.snapshots(wanted))
        return {contracts[s.con_id]: s.halted for s in snaps if s.con_id in contracts}

    # ---- internals ------------------------------------------------------------------

    def _open_trades(self) -> Sequence[IbTrade]:
        """Every open order of the account. The master client's own view
        holds them all. Any other client asks with ``reqAllOpenOrders``."""
        if self.is_master:
            return self._guard("open orders", self.client.open_trades)
        return self._guard("open orders", self.client.all_open_trades)

    def _guard[T](self, action: str, fn: Callable[[], T]) -> T:
        try:
            return fn()
        except (IbApiError, ConnectionError, TimeoutError) as exc:
            raise to_broker_error(exc, action=action) from exc

    def _state_of(self, trade: IbTrade, filled: float) -> OrderState:
        """Our state for ``trade``. Who cancelled it is IBKR's word when it
        gives one, else ``trader`` when this broker sent the cancel."""
        origin = trade.cancel_origin
        if origin is None and trade.order_ref in self._cancels_sent:
            origin = "trader"
        return ibkr_state(
            trade.status,
            filled=filled,
            time_in_force=_TIF_BACK.get(trade.tif or ""),
            cancel_origin=origin,
        )

    def _find_trade(self, ref: str) -> IbTrade | None:
        for t in self._open_trades():
            if t.order_ref == ref:
                return t
        if self.is_master and self.client_id is not None and ref not in self._refs:
            # not sent by this process: another client's order, and the
            # gateway's master setting may be missing, so ask every client
            for t in self._guard("open orders", self.client.all_open_trades):
                if t.order_ref == ref:
                    return t
        completed = [
            t for t in self._guard("completed orders", self.client.completed_trades)
            if t.order_ref == ref
        ]  # fmt: skip
        return completed[-1] if completed else None

    def _ticker_of(self, contract: IbContract) -> str:
        """Our ticker for a contract: the cached one, else the one its market
        and symbol name, else its raw IBKR symbol (not covered)."""
        ticker = self.resolver.ticker_for(contract.con_id) or ticker_for_contract(contract)
        if ticker is None:
            _log.info("ibkr.contract.unmapped", con_id=contract.con_id)
            return contract.symbol
        return ticker

    def price_magnifier(self, contract: IbContract) -> int:
        """IBKR price units per currency unit for ``contract`` (100 for a
        London stock in pence). The cached contract's, else the one a lookup
        of its ticker finds. A contract we cannot resolve counts as 1."""
        cached = self.resolver.cache.by_con_id(contract.con_id)
        if cached is not None:
            return cached.price_magnifier
        ticker = ticker_for_contract(contract)
        if ticker is None:
            return 1
        try:
            resolved = self.resolver.resolve(ticker)
        except (BrokerError, UnsupportedTickerError) as exc:
            _log.warning("ibkr.contract.magnifier_unknown", con_id=contract.con_id, error=str(exc))
            return 1
        return resolved.price_magnifier if resolved.con_id == contract.con_id else 1

    def to_major(self, price: float, contract: IbContract) -> float:
        """An IBKR price of ``contract`` in the currency's major unit."""
        return to_major(price, self.price_magnifier(contract))

    def _client_id_for(self, ref: str) -> str:
        known = self._refs.get(ref)
        if known is not None:
            return known
        if self._ref_lookup is not None:
            looked = self._ref_lookup(ref)
            if looked is not None:
                self._refs[ref] = looked
                return looked
        return ref

    def _session_executions(self) -> list[Execution]:
        account = self.account_id
        out: list[Execution] = []
        for e in self._guard("executions", self.client.executions):
            if not e.order_ref:
                continue  # placed by hand: not ours (ownership by attribution)
            if e.account and e.account != account:
                continue
            if e.contract.is_currency:
                continue  # a currency conversion, not a fill of a ledger order
            out.append(self._to_execution(e))
        return out

    def _to_execution(self, e: IbExecution) -> Execution:
        return Execution(
            broker_exec_id=e.exec_id,
            client_id=option_broker.leg_client_id(self, e, self._client_id_for(e.order_ref)),
            ticker=self._ticker_of(e.contract),
            side=_side(e.side),
            quantity=e.shares,
            price=self.to_major(e.price, e.contract),
            executed_at=e.time,
            commission=e.commission,
            commission_currency=e.commission_currency,
        )


def _side(ib_side: str) -> OrderSide:
    return "buy" if ib_side.upper() in ("BOT", "BUY") else "sell"


def _opt(value: float | None) -> float | None:
    if value is None or value != value or abs(value) >= _UNSET_LIMIT:
        return None
    return float(value)


def _num(value: float | None) -> float:
    found = _opt(value)
    return 0.0 if found is None else found


def _book(ticker: str, answer: IbDepth, magnifier: int) -> OrderBook:
    def side(rows: tuple[tuple[float, float], ...]) -> tuple[BookLevel, ...]:
        return tuple(BookLevel(to_major(p, magnifier), size) for p, size in rows if p > 0 < size)

    return OrderBook(ticker, bids=side(answer.bids), asks=side(answer.asks), as_of=answer.time)


def _opt_price(value: float | None) -> float | None:
    found = _opt(value)
    return found if found is not None and found > 0 else None


#: Account value tags -> ``LiveAccountState`` fields.
_TAGS = {
    "NetLiquidation": "equity",
    "TotalCashValue": "cash",
    "SettledCash": "settled_cash",
    "AvailableFunds": "available_funds",
    "BuyingPower": "buying_power",
    "ExcessLiquidity": "excess_liquidity",
    "DayTradesRemaining": "day_trades_remaining",
    "FullInitMarginReq": "initial_margin",
    "FullMaintMarginReq": "maintenance_margin",
}


def account_state(
    values: Sequence[IbAccountValue], *, account_id: str, account_type: AccountType
) -> LiveAccountState:
    """``LiveAccountState`` from IBKR account values. The base currency is
    the currency of ``NetLiquidation``. Cash per currency comes from the
    ``CashBalance`` rows (the ``$LEDGER`` values)."""
    found: dict[str, float] = {}
    base: str | None = None
    by_currency: dict[str, float] = {}
    for v in values:
        if v.account and v.account != account_id:
            continue
        number = _parse(v.value)
        if v.tag == "CashBalance" and v.currency and v.currency != "BASE":
            if number is not None:
                by_currency[v.currency] = number
            continue
        field = _TAGS.get(v.tag)
        if field is None or number is None:
            continue
        found[field] = number
        if v.tag == "NetLiquidation" and v.currency and v.currency != "BASE":
            base = v.currency
    if "equity" not in found:
        raise BrokerError("IBKR sent no NetLiquidation for the account")
    day_trades = found.get("day_trades_remaining")
    return LiveAccountState(
        equity=found["equity"],
        cash=found.get("cash", 0.0),
        settled_cash=found.get("settled_cash", found.get("cash", 0.0)),
        available_funds=found.get("available_funds", 0.0),
        buying_power=found.get("buying_power", 0.0),
        currency=base or "USD",
        account_type=account_type,
        excess_liquidity=found.get("excess_liquidity"),
        # IBKR sends -1 for "no limit"
        day_trades_remaining=int(day_trades)
        if day_trades is not None and day_trades >= 0
        else None,
        initial_margin=found.get("initial_margin", 0.0),
        maintenance_margin=found.get("maintenance_margin", 0.0),
        cash_by_currency=by_currency,
        account_id=account_id,
        reported_type=reported_account_type(values, account_id=account_id),
    )


#: Account value tags that may name the margin type. IBKR sends
#: ``TradingType-S`` (``STKMRGN``, ``STKCASH``) in the account updates, and
#: ``AccountType`` sometimes names the type too. The live contract test
#: records which one a real account sends (roadmap 19.13).
MARGIN_TYPE_TAGS = ("TradingType-S", "TradingType", "MarginType", "AccountType")
_MARGIN_WORDS = ("MRGN", "MARGIN", "REGT", "REG T", "PMRGN")


def reported_account_type(
    values: Sequence[IbAccountValue], *, account_id: str
) -> AccountType | None:
    """The account type IBKR reports: ``margin`` when a type tag names a
    margin account, ``cash`` when one names a cash account, ``None`` when
    no tag says. A tag that says cash wins over one that says margin, so a
    doubt never reads as margin."""
    found: set[AccountType] = set()
    for v in values:
        if v.account and v.account != account_id:
            continue
        if v.tag not in MARGIN_TYPE_TAGS or not v.value:
            continue
        text = v.value.strip().upper()
        if "CASH" in text:
            found.add("cash")
        elif any(word in text for word in _MARGIN_WORDS):
            found.add("margin")
    if "cash" in found:
        return "cash"
    return "margin" if found else None


def _parse(value: str) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None
