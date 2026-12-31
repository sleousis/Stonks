"""``IbAsyncClient``: the ``IbClient`` protocol over ``ib_async`` (roadmap 19.2).

The only module that imports ``ib_async``. It runs the library on its own
event loop thread (:class:`~stonks.execution.brokers.ibkr.session.LoopThread`)
and turns every vendor object into our plain types before it leaves:
contracts, orders, trades, executions with commission reports, positions,
account values, what-if answers and ticker snapshots.

- ``connect`` retries with backoff and jitter (capped at 60 seconds) up to
  the endpoint's deadline. It asks for market data type 3, so IBKR sends
  live data where there is a subscription and delayed data otherwise, and
  says which (``IbSnapshot.market_data_type``).
- The error event keeps the link state: 1100 marks the link lost until a
  1101 or 1102, 10197 marks a competing session until the server time is read.
  An order's own error (201, 110, 103, ...) is raised from ``place_order``.
- ``place_order`` waits until IBKR acknowledges the order (a status past
  ``PendingSubmit``) or rejects it. No answer in time raises
  ``TimeoutError``, which the broker turns into an unknown outcome.
- Requests other than submits and cancels go through a token bucket, one
  token per message. ``ib_async`` has its own queue behind it. A submit
  goes to the front of that queue and a cancel skips it (REQ-EXEC-BRK-14).
- ``ib_async`` drops the completed status of a completed order, which
  says who cancelled it. The client keeps it by ``permId`` as the decoder
  hands it over, so ``IbTrade.cancel_origin`` can tell a cancel by hand
  from an expiry (roadmap 19.16).
- ``ib_async`` 3 types prices and quantities as ``Decimal | None`` and uses
  ``None`` for every unset value. Orders go out as the decimals our floats
  print as (:func:`_dec`). Reads map ``None`` to what 2.x gave (0 or
  ``None``), and an unreported market data type to 3 (delayed), so unknown
  data never reads as live.
"""

from __future__ import annotations

import asyncio
import math
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

from ib_async import IB, ComboLeg, Contract, TagValue
from ib_async import Order as IbAsyncOrder

from stonks.core.clock import SYSTEM_CLOCK
from stonks.execution.brokers.base import MAX_DEPTH_TICKERS
from stonks.execution.brokers.ibkr.client import (
    IbAccountValue,
    IbAction,
    IbApiError,
    IbComboLeg,
    IbConnectionError,
    IbContract,
    IbContractDetails,
    IbContractQuery,
    IbDepth,
    IbEndpoint,
    IbExecution,
    IbLinkStatus,
    IbOptionParams,
    IbOptionSnapshot,
    IbOrderRequest,
    IbPosition,
    IbShortability,
    IbSnapshot,
    IbTrade,
    IbWhatIf,
    merge_corrections,
)
from stonks.execution.brokers.ibkr.errors import classify, is_info
from stonks.execution.brokers.ibkr.session import LoopThread, TokenBucket, retry_until
from stonks.execution.brokers.ibkr.status import cancel_origin
from stonks.logging import get_logger

_log = get_logger("stonks.execution.brokers.ibkr.client")


#: IBKR's "not set" for a double.
UNSET = 1.7976931348623157e308
#: Statuses that mean IBKR has not acknowledged an order yet.
_UNACKED = frozenset({"", "PendingSubmit", "ApiPending"})
#: Order errors that answer a submit (the order is refused or in doubt).
_ORDER_ERROR_KINDS = frozenset({"rejected", "bad_tick", "duplicate_order_id"})
_ACK_POLL_SECONDS = 0.05
#: Market data type 3: live where subscribed, else delayed.
_MARKET_DATA_TYPE = 3
#: What an unreported market data type counts as: delayed, never live.
_UNKNOWN_MARKET_DATA_TYPE = 3
#: The bucket: a full burst plus a second of refill stays under the 45
#: messages a second at which ``ib_async`` starts to queue, so submits find
#: its queue empty.
_PACE_RATE = 25.0
_PACE_BURST = 15.0
#: Generic tick list for the shortable indicator and shares.
_SHORTABLE_TICKS = "236"
#: How long a book may take to arrive, and how long to wait for more levels
#: once both sides have one.
_DEPTH_WAIT_SECONDS = 2.0
_DEPTH_SETTLE_SECONDS = 0.4
_DEPTH_SLOTS: dict[tuple[str, int], threading.BoundedSemaphore] = {}
_DEPTH_LOCK = threading.Lock()


def _depth_slots(endpoint: IbEndpoint) -> threading.BoundedSemaphore:
    """The market depth allowance of one gateway, for every session on it."""
    with _DEPTH_LOCK:
        return _DEPTH_SLOTS.setdefault(
            (endpoint.host, endpoint.port), threading.BoundedSemaphore(MAX_DEPTH_TICKERS)
        )


class IbAsyncClient:
    def __init__(
        self,
        endpoint: IbEndpoint,
        *,
        ib_factory: Callable[[], Any] = IB,
        loop_thread: LoopThread | None = None,
        pacing: TokenBucket | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.endpoint = endpoint
        self._thread = loop_thread or LoopThread(name=f"ibkr-{endpoint.host}-{endpoint.client_id}")
        self._pacing = pacing or TokenBucket(_PACE_RATE, _PACE_BURST)
        self._sleep = sleep
        self._lock = threading.Lock()
        #: One attempt at a time: brokers on several threads share a session.
        self._connecting = threading.Lock()
        self._link_ok = True
        self._competing = False
        #: 10197 notices so far: one that comes during a read outlives it.
        self._competing_notices = 0
        self._last_error: tuple[int, str] | None = None
        self._connects = 0
        self._req_errors: dict[int, tuple[int, str]] = {}
        #: conId -> who reads its book. ib_async keeps one stream a contract,
        #: so the first reader to finish would end it for the others.
        self._book_turns: dict[int, threading.Lock] = {}
        self.ib: Any = self._thread.call(ib_factory, endpoint.request_timeout)
        self.ib.errorEvent += self._on_error
        #: permId -> IBKR's completed status text (who cancelled it)
        self._completed_status: dict[int, str] = {}
        self._keep_completed_status()

    def _keep_completed_status(self) -> None:
        """Wrap the decoder's ``completedOrder`` callback to keep the
        completed status ``ib_async`` drops."""
        wrapper = getattr(self.ib, "wrapper", None)
        original = getattr(wrapper, "completedOrder", None)
        if wrapper is None or not callable(original):
            return

        def completed_order(contract: Any, order: Any, order_state: Any) -> None:
            text = str(getattr(order_state, "completedStatus", "") or "")
            perm = int(getattr(order, "permId", 0) or 0)
            if perm and text:
                with self._lock:
                    self._completed_status[perm] = text
            original(contract, order, order_state)

        wrapper.completedOrder = completed_order

    # ---- session ---------------------------------------------------------------------

    def _on_error(self, req_id: int, code: int, message: str, *_: Any) -> None:
        with self._lock:
            if code == 1100:
                self._link_ok = False
            elif code in (1101, 1102):
                self._link_ok = True
            elif code == 10197:
                self._competing = True
                self._competing_notices += 1
            if not is_info(code):
                self._last_error = (code, message)
                if req_id >= 0:
                    self._req_errors[req_id] = (code, message)
        log = _log.info if is_info(code) else _log.warning
        log("ibkr.gateway_message", code=code, req_id=req_id, message=message[:200])

    def _connected(self) -> bool:
        return bool(self._thread.call(self.ib.isConnected, self.endpoint.request_timeout))

    def connect(self) -> None:
        self.connect_within(self.endpoint.reconnect_deadline)

    def connect_within(self, deadline: float) -> None:
        """Connect, trying again with backoff for up to ``deadline`` seconds
        (0: one try)."""
        if self._connected():
            return
        kwargs: dict[str, Any] = {
            "deadline_seconds": deadline,
            "retry_on": (IbConnectionError,),
            "on_retry": _log_retry,
        }
        if self._sleep is not None:
            kwargs["sleep"] = self._sleep
        retry_until(self._connect_once, **kwargs)

    def _connect_once(self) -> None:
        with self._connecting:
            if not self._connected():
                self._open()

    def _open(self) -> None:
        ep = self.endpoint
        try:
            self._thread.run(
                lambda: self.ib.connectAsync(
                    ep.host,
                    ep.port,
                    clientId=ep.client_id,
                    timeout=ep.connect_timeout,
                    readonly=ep.readonly,
                    # without it a start-up read that times out is only
                    # logged, and the account reads as empty. A read-only
                    # role (health, stream) uses none of those reads.
                    raiseSyncErrors=not ep.readonly,
                ),
                ep.connect_timeout + 2.0,
            )
        except (OSError, TimeoutError) as exc:
            self._thread.call(self.ib.disconnect, ep.request_timeout)
            raise IbConnectionError(f"{type(exc).__name__}: {exc}") from exc
        with self._lock:
            self._link_ok = True
            self._competing = False
            self._connects += 1
        self._thread.call(lambda: self.ib.reqMarketDataType(_MARKET_DATA_TYPE), ep.request_timeout)
        _log.info("ibkr.connected", client_id=ep.client_id)

    def disconnect(self) -> None:
        self._thread.call(self.ib.disconnect, self.endpoint.request_timeout)

    def close(self) -> None:
        """Disconnect and stop the session thread."""
        try:
            self.disconnect()
        finally:
            self._thread.stop()

    def status(self) -> IbLinkStatus:
        connected = self._connected()
        with self._lock:
            return IbLinkStatus(
                connected=connected,
                link_ok=self._link_ok,
                competing=self._competing,
                last_error=self._last_error,
                connects=self._connects,
            )

    # ---- plumbing --------------------------------------------------------------------

    def _need(self) -> None:
        if not self._connected():
            raise IbConnectionError("IB Gateway is not connected")

    def _call[T](self, fn: Callable[[], T], *, paced: bool = True) -> T:
        self._need()
        if paced:
            self._pacing.acquire()
        else:
            self._pacing.charge()
        return self._thread.call(fn, self.endpoint.request_timeout)

    def _run(
        self, factory: Callable[[], Any], *, messages: int = 1, timeout: float | None = None
    ) -> Any:
        self._need()
        self._pacing.acquire(max(1, messages))
        return self._thread.run(factory, timeout or self.endpoint.request_timeout)

    # ---- reads -----------------------------------------------------------------------

    def managed_accounts(self) -> Sequence[str]:
        return [str(a) for a in self._call(self.ib.managedAccounts)]

    def server_time(self) -> datetime:
        """IBKR's time. An answer also ends a competing session notice
        (10197), which IBKR sends with a quote and never takes back."""
        with self._lock:
            notices = self._competing_notices
        now = _utc(self._run(self.ib.reqCurrentTimeAsync))
        with self._lock:
            if notices == self._competing_notices:
                self._competing = False
        return now

    def contract_details(self, query: IbContractQuery) -> Sequence[IbContractDetails]:
        found = self._run(lambda: self.ib.reqContractDetailsAsync(query_contract(query)))
        return [from_details(d) for d in _items(found)]

    def open_trades(self) -> Sequence[IbTrade]:
        return [from_trade(t) for t in self._call(self.ib.openTrades)]

    def all_open_trades(self) -> Sequence[IbTrade]:
        found = self._run(self.ib.reqAllOpenOrdersAsync)
        return [from_trade(t) for t in _items(found)]

    def completed_trades(self) -> Sequence[IbTrade]:
        found = self._run(lambda: self.ib.reqCompletedOrdersAsync(False))
        with self._lock:
            texts = dict(self._completed_status)
        return [
            from_trade(t, completed_status=texts.get(int(t.order.permId or 0)))
            for t in _items(found)
        ]

    def executions(self) -> Sequence[IbExecution]:
        self._run(self.ib.reqExecutionsAsync)
        # the cached fills carry the commission reports that came later; a
        # correction replaces the execution it corrects
        fills = self._thread.call(self.ib.fills, self.endpoint.request_timeout)
        return merge_corrections([from_fill(f) for f in fills])

    def positions(self, account: str) -> Sequence[IbPosition]:
        return [from_position(p) for p in self._call(lambda: self.ib.positions(account))]

    def account_values(self, account: str) -> Sequence[IbAccountValue]:
        values = self._call(lambda: self.ib.accountValues(account))
        if not values:
            values = self._run(lambda: self.ib.accountSummaryAsync(account))
        return [from_account_value(v) for v in _items(values)]

    def what_if(self, contract: IbContract, order: IbOrderRequest) -> IbWhatIf:
        state = self._run(lambda: self.ib.whatIfOrderAsync(to_contract(contract), to_order(order)))
        return from_order_state(state)

    def snapshots(self, contracts: Sequence[IbContract]) -> Sequence[IbSnapshot]:
        return [from_ticker(t) for t in self._tickers(contracts)]

    def _tickers(self, contracts: Sequence[IbContract]) -> list[Any]:
        """One snapshot per contract, those that answered in time. A quiet
        one is left out and never costs the others theirs. Raises when none
        answered."""
        wanted = [to_contract(c) for c in contracts]
        if not wanted:
            return []
        limit = self.endpoint.snapshot_timeout

        async def collect() -> list[Any]:
            tasks = [asyncio.ensure_future(self.ib.reqTickersAsync(c)) for c in wanted]
            try:
                await asyncio.wait(tasks, timeout=limit)
            finally:
                for task in tasks:
                    task.cancel()  # does nothing to one that is done
            ended = [t for t in tasks if t.done() and not t.cancelled()]
            answered = [t for t in ended if t.exception() is None]
            if not answered:
                failed = next((e for t in ended if (e := t.exception()) is not None), None)
                raise failed or TimeoutError(f"no quote in {limit:g} s")
            if len(answered) < len(wanted):
                _log.warning(
                    "ibkr.snapshots.incomplete",
                    missing=[w.conId for w, t in zip(wanted, tasks, strict=True)
                             if t not in answered],
                    asked=len(wanted),
                )  # fmt: skip
            return [ticker for t in answered for ticker in _items(t.result())]

        return self._run(collect, messages=len(wanted), timeout=limit + 2.0)

    def shortability(self, contracts: Sequence[IbContract]) -> Sequence[IbShortability]:
        """The shortable ticks (generic tick 236) of each contract. IBKR
        sends them only on a streaming request, so this subscribes, waits
        until every answer arrived (or most of the request timeout passed)
        and cancels again. A contract with no answer has ``indicator=None``."""
        wanted = [to_contract(c) for c in contracts]
        wait = max(0.1, self.endpoint.request_timeout * 0.8)

        async def collect() -> list[IbShortability]:
            tickers = [self.ib.reqMktData(c, _SHORTABLE_TICKS, False, False) for c in wanted]
            try:
                loop = asyncio.get_running_loop()
                deadline = loop.time() + wait
                while True:
                    if loop.time() >= deadline:
                        break
                    if not any(_missing(t.shortable) for t in tickers):
                        break
                    await asyncio.sleep(_ACK_POLL_SECONDS)
            finally:
                for c in wanted:
                    self.ib.cancelMktData(c)
            return [from_shortable(t) for t in tickers]

        # one message to subscribe and one to cancel each
        return self._run(collect, messages=2 * len(wanted))

    def depth(self, contracts: Sequence[IbContract], levels: int) -> Sequence[IbDepth]:
        """The order book of each contract (REQ-LEAD-TICK-5). IBKR streams
        it, so this subscribes, waits until the book is there and cancels
        again. A login without market depth gets an error and an empty book.
        IBKR allows three books at a time for one login, whatever the number
        of sessions: the slots are shared by gateway. Threads that share this
        session take turns at one contract. A contract that gets no turn or
        no slot in time is left out."""
        slots = _depth_slots(self.endpoint)
        found: list[IbDepth] = []
        for contract in contracts:
            with self._lock:
                turn = self._book_turns.setdefault(contract.con_id, threading.Lock())
            if not turn.acquire(timeout=_DEPTH_WAIT_SECONDS):
                _log.info("ibkr.depth.busy", con_id=contract.con_id)
                continue
            try:
                if not slots.acquire(timeout=_DEPTH_WAIT_SECONDS):
                    _log.info("ibkr.depth.busy", con_id=contract.con_id)
                    continue
                try:
                    found.append(self._one_book(to_contract(contract), levels))
                finally:
                    slots.release()
            finally:
                turn.release()
        return found

    def _one_book(self, contract: Contract, levels: int) -> IbDepth:
        smart = contract.exchange == "SMART"
        wait = min(_DEPTH_WAIT_SECONDS, max(0.1, self.endpoint.request_timeout * 0.8))
        with self._lock:
            known_errors = set(self._req_errors)

        def refused() -> bool:
            with self._lock:
                return any(
                    classify(code) == "no_market_data"
                    for req_id, (code, _) in self._req_errors.items()
                    if req_id not in known_errors
                )

        async def collect() -> IbDepth:
            ticker = self.ib.reqMktDepth(contract, levels, smart)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + wait
            settled: float | None = None
            try:
                while loop.time() < deadline:
                    rows = (len(ticker.domBids), len(ticker.domAsks))
                    # An error counts only while the book is empty: other
                    # requests of a shared session get errors too.
                    if min(rows) >= levels or (max(rows) == 0 and refused()):
                        break
                    if min(rows) > 0:  # a thin book never has every level
                        settled = settled or loop.time() + _DEPTH_SETTLE_SECONDS
                        if loop.time() >= settled:
                            break
                    await asyncio.sleep(_ACK_POLL_SECONDS)
                return from_depth(contract.conId, ticker, levels)
            finally:
                self.ib.cancelMktDepth(contract, smart)

        return self._run(collect)

    # ---- options (roadmap 17.8) -----------------------------------------------------

    def option_params(self, symbol: str, underlying_con_id: int) -> Sequence[IbOptionParams]:
        """``reqSecDefOptParams``: the expiries and strikes per exchange and
        trading class of a stock's options."""
        found = self._run(
            lambda: self.ib.reqSecDefOptParamsAsync(symbol, "", "STK", underlying_con_id)
        )
        return [from_option_params(p) for p in _items(found)]

    def option_snapshots(self, contracts: Sequence[IbContract]) -> Sequence[IbOptionSnapshot]:
        """Option quotes with IBKR's model Greeks. Live values need the
        OPRA market data add-on, else IBKR sends delayed ones (type 3)."""
        return [from_option_ticker(t) for t in self._tickers(contracts)]

    # ---- orders ----------------------------------------------------------------------

    def place_order(self, contract: IbContract, order: IbOrderRequest) -> IbTrade:
        ib_contract, ib_order = to_contract(contract), to_order(order)
        trade = self._call(
            lambda: _ahead_of_queue(self.ib, lambda: self.ib.placeOrder(ib_contract, ib_order)),
            paced=False,
        )
        order_id = int(trade.order.orderId)

        async def acknowledged() -> None:
            while True:
                if trade.orderStatus.status not in _UNACKED:
                    return
                with self._lock:
                    if order_id in self._req_errors:
                        return
                await asyncio.sleep(_ACK_POLL_SECONDS)

        self._thread.run(acknowledged, self.endpoint.request_timeout)
        with self._lock:
            error = self._req_errors.pop(order_id, None)
        if error is not None and classify(error[0]) in _ORDER_ERROR_KINDS:
            raise IbApiError(error[0], error[1], req_id=order_id)
        return self._thread.call(lambda: from_trade(trade), self.endpoint.request_timeout)

    def cancel_order(self, order_id: int) -> None:
        def cancel() -> None:
            # order ids are per client, so our own order wins a clash
            found = [t for t in self.ib.openTrades() if int(t.order.orderId) == order_id]
            own = [t for t in found if int(t.order.clientId or 0) == self.endpoint.client_id]
            if not found:
                raise IbApiError(135, f"no open order with id {order_id}", req_id=order_id)
            order = (own or found)[0].order
            _past_queue(self.ib, lambda: self.ib.cancelOrder(order))

        self._call(cancel, paced=False)

    def global_cancel(self) -> None:
        self._call(lambda: _past_queue(self.ib, self.ib.reqGlobalCancel), paced=False)


def _queue_of(ib: Any) -> tuple[Any, Any] | None:
    """``ib_async``'s socket client and its queue of messages held back by
    its own throttle, or ``None`` when this build has neither."""
    client = getattr(ib, "client", None)
    queue = getattr(client, "_msgQ", None)
    return None if client is None or queue is None else (client, queue)


def _ahead_of_queue[T](ib: Any, send: Callable[[], T]) -> T:
    """``send`` with its message put before the queued reads. It still
    counts against IBKR's messages a second. Loop thread only."""
    found = _queue_of(ib)
    held = len(found[1]) if found else 0
    result = send()
    if found and held:
        # a message that had to queue sits at the end: bring it to the front
        found[1].rotate(max(0, len(found[1]) - held))
    return result


def _past_queue[T](ib: Any, send: Callable[[], T]) -> T:
    """``send`` with the throttle off and the queued reads set aside, so a
    cancel goes out now. The queue's own timer sends the reads later. Loop
    thread only."""
    found = _queue_of(ib)
    if found is None:
        return send()
    client, queue = found
    held, limit = list(queue), client.MaxRequests
    queue.clear()
    client.MaxRequests = 0
    try:
        return send()
    finally:
        client.MaxRequests = limit
        queue.extend(held)


def _log_retry(attempt: int, wait: float, exc: BaseException) -> None:
    _log.warning("ibkr.reconnect", attempt=attempt, wait_seconds=round(wait, 2), error=str(exc))


def _items(value: Any) -> list[Any]:
    """A vendor list (or ``None``) as a plain list."""
    return list(cast("list[Any]", value)) if value else []


# ---- vendor objects onto our types ------------------------------------------------------


def _opt(value: Any) -> float | None:
    """A number, or ``None`` for IBKR's unset values, NaN and blanks."""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or abs(number) >= UNSET:
        return None
    return number


def _num(value: Any) -> float:
    """A number, or 0.0 where IBKR sent none (ib_async 3 gives ``None``)."""
    return _opt(value) or 0.0


def _dec(value: float) -> Decimal:
    """The decimal a float prints as (``0.1`` is ``Decimal("0.1")``), not
    its binary expansion, for the ``Decimal`` fields of ib_async 3."""
    return Decimal(repr(float(value)))


def _data_type(value: Any) -> int:
    """IBKR's market data type, or delayed when it was not reported."""
    return int(cast(int, value)) if value else _UNKNOWN_MARKET_DATA_TYPE


def _utc(value: Any) -> datetime:
    if not isinstance(value, datetime):
        return datetime.now(UTC)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _text(value: Any) -> str | None:
    return str(value) if value else None


def from_contract(c: Any) -> IbContract:
    sec_type = str(c.secType or "STK")
    option = sec_type in ("OPT", "FOP")
    legs = tuple(
        IbComboLeg(
            con_id=int(leg.conId),
            ratio=int(leg.ratio),
            action="BUY" if str(leg.action).upper() == "BUY" else "SELL",
            exchange=str(leg.exchange or "SMART"),
        )
        for leg in _items(getattr(c, "comboLegs", None))
    )
    return IbContract(
        con_id=int(c.conId),
        symbol=str(c.symbol),
        sec_type=sec_type,
        currency=str(c.currency),
        exchange=str(c.exchange or "SMART"),
        primary_exchange=_text(c.primaryExchange),
        trading_class=_text(c.tradingClass),
        local_symbol=_text(c.localSymbol),
        last_trade_date=_text(c.lastTradeDateOrContractMonth) if option else None,
        strike=_opt(c.strike) if option else None,
        right=_text(c.right) if option else None,
        multiplier=_text(c.multiplier) if option else None,
        combo_legs=legs,
    )


def to_contract(c: IbContract) -> Contract:
    if c.sec_type == "BAG":
        return Contract(
            symbol=c.symbol,
            secType="BAG",
            exchange=c.exchange or "SMART",
            currency=c.currency,
            comboLegs=[
                ComboLeg(
                    conId=leg.con_id,
                    ratio=leg.ratio,
                    action=leg.action,
                    exchange=leg.exchange or "SMART",
                )
                for leg in c.combo_legs
            ],
        )
    return Contract(
        conId=c.con_id,
        symbol=c.symbol,
        secType=c.sec_type,
        exchange=c.exchange or "SMART",
        primaryExchange=c.primary_exchange or "",
        currency=c.currency,
    )


def query_contract(q: IbContractQuery) -> Contract:
    if q.sec_type == "OPT":
        return Contract(
            secType="OPT",
            symbol=q.symbol,
            exchange=q.exchange,
            currency=q.currency,
            lastTradeDateOrContractMonth=q.last_trade_date or "",
            strike=q.strike or 0.0,
            right=q.right or "",
            multiplier=q.multiplier or "",
        )
    if q.isin:
        return Contract(
            secType=q.sec_type,
            secIdType="ISIN",
            secId=q.isin,
            exchange=q.exchange,
            currency=q.currency,
        )
    return Contract(
        secType=q.sec_type,
        symbol=q.symbol,
        exchange=q.exchange,
        primaryExchange=q.primary_exchange or "",
        currency=q.currency,
    )


def from_details(d: Any) -> IbContractDetails:
    isin = next((str(t.value) for t in _items(d.secIdList) if t.tag == "ISIN"), None)
    magnifier = int(d.priceMagnifier or 1)
    return IbContractDetails(
        contract=from_contract(d.contract),
        min_tick=_num(d.minTick),
        price_magnifier=max(1, magnifier),
        long_name=_text(d.longName),
        isin=isin,
    )


def to_order(req: IbOrderRequest) -> IbAsyncOrder:
    order = IbAsyncOrder(
        action=req.action,
        totalQuantity=_dec(req.total_quantity),
        orderType=req.order_type,
        tif=req.tif,
        orderRef=req.order_ref,
        account=req.account,
        outsideRth=req.outside_rth,
        transmit=req.transmit,
    )
    if req.limit_price is not None:
        order.lmtPrice = _dec(req.limit_price)
    if req.aux_price is not None:
        order.auxPrice = _dec(req.aux_price)
    if req.oca_group:
        order.ocaGroup = req.oca_group
        order.ocaType = req.oca_type or 2
    if req.algo_strategy:  # roadmap 23.16
        order.algoStrategy = req.algo_strategy
        order.algoParams = [TagValue(tag, value) for tag, value in req.algo_params]
    return order


def from_trade(t: Any, *, completed_status: str | None = None) -> IbTrade:
    """Our trade for an ``ib_async`` trade. ``completed_status``: IBKR's
    completed status text, which names who cancelled it."""
    order, status = t.order, t.orderStatus
    filled = _opt(status.filled) or 0.0
    if filled <= 0:
        filled = _opt(order.filledQuantity) or 0.0
    last_error = next((e for e in reversed(list(t.log or [])) if getattr(e, "errorCode", 0)), None)
    action: IbAction = "BUY" if str(order.action).upper() == "BUY" else "SELL"
    avg = _opt(status.avgFillPrice)
    return IbTrade(
        order_id=int(order.orderId),
        perm_id=int(status.permId or order.permId or 0),
        order_ref=str(order.orderRef or ""),
        contract=from_contract(t.contract),
        action=action,
        total_quantity=_num(order.totalQuantity),
        status=str(status.status),
        filled=filled,
        avg_fill_price=avg if avg else None,
        tif=_text(order.tif),
        account=_text(order.account),
        reason=None if last_error is None else str(last_error.message),
        reason_code=None if last_error is None else int(last_error.errorCode),
        cancel_origin=cancel_origin(completed_status),
        client_id=int(order.clientId) if order.clientId is not None else None,
    )


def from_fill(f: Any) -> IbExecution:
    e: Any = f.execution
    report: Any = f.commissionReport
    commission: float | None = None
    currency: str | None = None
    if report is not None and report.execId:
        commission, currency = _opt(report.commissionAndFees), _text(report.currency)
    return IbExecution(
        exec_id=str(e.execId),
        order_ref=str(e.orderRef or ""),
        perm_id=int(e.permId),
        contract=from_contract(f.contract),
        side=str(e.side),
        shares=_num(e.shares),
        price=_num(e.price),
        time=_utc(e.time),
        account=_text(e.acctNumber),
        commission=commission,
        commission_currency=currency,
    )


def from_position(p: Any) -> IbPosition:
    return IbPosition(
        account=str(p.account),
        contract=from_contract(p.contract),
        position=_num(p.position),
        avg_cost=_num(p.avgCost),
    )


def from_account_value(v: Any) -> IbAccountValue:
    return IbAccountValue(
        account=str(v.account), tag=str(v.tag), value=str(v.value), currency=str(v.currency or "")
    )


def from_order_state(s: Any) -> IbWhatIf:
    return IbWhatIf(
        init_margin_change=_opt(s.initMarginChange),
        maint_margin_change=_opt(s.maintMarginChange),
        equity_with_loan_after=_opt(s.equityWithLoanAfter),
        commission=_opt(s.commissionAndFees),
        commission_currency=_text(s.commissionCurrency),
        warning=_text(s.warningText),
    )


def _missing(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def from_shortable(t: Any) -> IbShortability:
    indicator = None if _missing(t.shortable) else float(t.shortable)
    shares = None if _missing(t.shortableShares) else float(t.shortableShares)
    return IbShortability(con_id=int(t.contract.conId), indicator=indicator, shares=shares)


def from_depth(con_id: int, t: Any, levels: int) -> IbDepth:
    def side(rows: Any) -> tuple[tuple[float, float], ...]:
        return tuple((float(r.price), float(r.size)) for r in list(rows)[:levels])

    when = getattr(t, "time", None)
    return IbDepth(
        con_id=int(con_id),
        bids=side(t.domBids),
        asks=side(t.domAsks),
        time=_utc(when) if when is not None else SYSTEM_CLOCK.now(),
    )


def from_option_params(p: Any) -> IbOptionParams:
    return IbOptionParams(
        exchange=str(p.exchange),
        trading_class=str(p.tradingClass),
        multiplier=str(p.multiplier),
        expirations=tuple(str(e) for e in (p.expirations or ())),
        strikes=tuple(float(s) for s in (p.strikes or ())),
    )


def from_option_ticker(t: Any) -> IbOptionSnapshot:
    """A ticker with IBKR's model Greeks (``modelGreeks``: theta per day,
    vega per vol point, per share)."""
    greeks = getattr(t, "modelGreeks", None)

    def g(name: str) -> float | None:
        return _opt(getattr(greeks, name, None)) if greeks is not None else None

    call_oi, put_oi = (
        _opt(getattr(t, "callOpenInterest", None)),
        _opt(getattr(t, "putOpenInterest", None)),
    )
    right = str(getattr(t.contract, "right", "") or "").upper()
    open_interest = call_oi if right.startswith("C") else put_oi
    return IbOptionSnapshot(
        con_id=int(t.contract.conId),
        bid=_opt(t.bid),
        ask=_opt(t.ask),
        last=_opt(t.last),
        time=_utc(t.time),
        volume=_opt(getattr(t, "volume", None)),
        open_interest=open_interest,
        iv=g("impliedVol"),
        delta=g("delta"),
        gamma=g("gamma"),
        vega=g("vega"),
        theta=g("theta"),
        underlying_price=g("undPrice"),
        market_data_type=_data_type(t.marketDataType),
    )


def from_ticker(t: Any) -> IbSnapshot:
    return IbSnapshot(
        con_id=int(t.contract.conId),
        last=_opt(t.last),
        bid=_opt(t.bid),
        ask=_opt(t.ask),
        time=_utc(t.time),
        market_data_type=_data_type(t.marketDataType),
        halted=_opt(getattr(t, "halted", None)),
    )
