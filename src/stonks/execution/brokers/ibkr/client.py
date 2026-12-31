"""The ``IbClient`` protocol and the plain types it speaks (roadmap 19.2).

``IbClient`` is the narrow, blocking view of an IB Gateway session the
broker needs. It is ours: every value crossing it is one of the frozen
dataclasses below, never an ``ib_async`` object. Two implementations:

- ``IbAsyncClient`` (``ib_async_client.py``) wraps ``ib_async`` on its own
  event loop thread (``session.py``). It is the only module that imports
  the vendor library.
- ``FakeIbGateway`` (``tests/fakes/ib_gateway.py``) is an in-memory gateway
  for hermetic tests.

Errors cross the protocol as :class:`IbApiError` (an IBKR error code and its
text), :class:`IbConnectionError` (the socket is gone) or ``TimeoutError``
(no answer in time). ``errors.py`` maps them onto the broker exceptions.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from stonks.core.finite import finite_number

#: IBKR's order actions.
IbAction = Literal["BUY", "SELL"]
#: The order types the adapter sends.
IbOrderType = Literal["MKT", "LMT", "STP", "STP LMT"]
#: IBKR's time in force codes the adapter sends.
IbTif = Literal["DAY", "GTC", "OPG", "IOC"]
#: The security type of a currency pair, which no book holds.
CASH = "CASH"
#: The security types of options, and what one contract counts unless it says.
OPTION_TYPES = frozenset({"OPT", "FOP"})
_OPTION_UNITS = 100.0
#: Who cancelled an order, as IBKR reports it: ``trader`` a person (in TWS,
#: the portal or through the API), ``system`` IBKR or the exchange (an
#: unfilled auction order, a day order at the close).
CancelOrigin = Literal["trader", "system"]


class IbApiError(RuntimeError):
    """IBKR answered a request with an error code."""

    def __init__(self, code: int, message: str, *, req_id: int = -1) -> None:
        self.code = code
        self.message = message
        self.req_id = req_id
        super().__init__(f"IBKR error {code}: {message}")


class IbConnectionError(ConnectionError):
    """The gateway socket is closed or could not be opened."""


@dataclass(frozen=True)
class IbContractQuery:
    """What to ask IBKR for. ``isin`` wins when set: IBKR then matches by
    ``secIdType = ISIN`` and the symbol is only a hint."""

    symbol: str
    currency: str
    sec_type: str = "STK"
    exchange: str = "SMART"
    primary_exchange: str | None = None
    isin: str | None = None
    #: An option (``sec_type = "OPT"``, roadmap 17.8): the expiry as
    #: ``YYYYMMDD``, the strike, ``C`` or ``P`` and the multiplier.
    last_trade_date: str | None = None
    strike: float | None = None
    right: str | None = None
    multiplier: str | None = None


@dataclass(frozen=True)
class IbComboLeg:
    """One leg of a combo (``BAG``) contract: a contract, a whole ratio and
    the leg's own action."""

    con_id: int
    ratio: int
    action: IbAction
    exchange: str = "SMART"


@dataclass(frozen=True)
class IbContract:
    """A qualified IBKR contract."""

    con_id: int
    symbol: str
    sec_type: str
    currency: str
    exchange: str = "SMART"
    primary_exchange: str | None = None
    trading_class: str | None = None
    local_symbol: str | None = None
    #: Option fields (``OPT``): the expiry as ``YYYYMMDD``, the strike,
    #: ``C`` or ``P`` and the multiplier as IBKR writes it (``"100"``).
    last_trade_date: str | None = None
    strike: float | None = None
    right: str | None = None
    multiplier: str | None = None
    #: The legs of a combo (``BAG``) contract, in the order they were sent.
    combo_legs: tuple[IbComboLeg, ...] = ()

    @property
    def is_currency(self) -> bool:
        """A currency pair. Its position is money and its trade a conversion,
        so neither is a holding or a trade of a book."""
        return self.sec_type == CASH

    @property
    def units(self) -> float:
        """What the price of one contract counts times in money: 1 for a
        share, the multiplier for an option (100 unless it names another)."""
        if self.sec_type not in OPTION_TYPES:
            return 1.0
        return finite_number(self.multiplier) or _OPTION_UNITS


@dataclass(frozen=True)
class IbContractDetails:
    contract: IbContract
    min_tick: float
    #: Price units per currency unit (100 for a London stock quoted in pence).
    price_magnifier: int = 1
    long_name: str | None = None
    isin: str | None = None


@dataclass(frozen=True)
class IbOrderRequest:
    """An order as IBKR reads it. ``what_if`` asks for a preview only."""

    action: IbAction
    total_quantity: float
    order_type: IbOrderType
    tif: IbTif
    order_ref: str
    account: str
    limit_price: float | None = None
    aux_price: float | None = None
    outside_rth: bool = False
    transmit: bool = True
    #: One-cancels-other group (``ocaGroup``). ``oca_type`` 2: a fill of one
    #: order reduces the others by the same quantity, with overfill blocked.
    oca_group: str | None = None
    oca_type: int | None = None
    #: An IBKR algo (roadmap 23.16): ``algoStrategy`` (``Adaptive``,
    #: ``Vwap``, ``Twap``) and its ``algoParams`` as tag and value strings.
    algo_strategy: str | None = None
    algo_params: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class IbTrade:
    """One order IBKR knows, open or completed."""

    order_id: int
    perm_id: int
    order_ref: str
    contract: IbContract
    action: IbAction
    total_quantity: float
    status: str
    filled: float = 0.0
    avg_fill_price: float | None = None
    tif: str | None = None
    account: str | None = None
    #: The last error IBKR sent for this order (a rejection's reason).
    reason: str | None = None
    #: The IBKR code of ``reason``.
    reason_code: int | None = None
    #: Who cancelled it, when IBKR says (roadmap 19.16).
    cancel_origin: CancelOrigin | None = None
    #: The API client id that placed the order (0 for TWS, ``None`` when
    #: unknown). Only that client, or the master client, may cancel it.
    client_id: int | None = None


@dataclass(frozen=True)
class IbExecution:
    """One execution, with its commission once the report arrived."""

    exec_id: str
    order_ref: str
    perm_id: int
    contract: IbContract
    #: ``BOT`` or ``SLD``.
    side: str
    shares: float
    price: float
    time: datetime
    account: str | None = None
    commission: float | None = None
    commission_currency: str | None = None


#: An IBKR execution id: two hex groups, a two digit group and the
#: correction number. A correction repeats the id with a higher last group.
_EXEC_ID = re.compile(r"^([0-9A-Fa-f]{8}\.[0-9A-Fa-f]{8}\.[0-9A-Fa-f]{2}\.)(\d{2})$")


def execution_key(exec_id: str) -> str:
    """The id of the execution ``exec_id`` corrects, or ``exec_id`` itself:
    an IBKR correction changes only the digits after the last period, so
    every version of one execution maps to its first version's id."""
    m = _EXEC_ID.match(exec_id)
    return f"{m.group(1)}01" if m is not None else exec_id


def _correction(exec_id: str) -> int:
    m = _EXEC_ID.match(exec_id)
    return int(m.group(2)) if m is not None else 0


def merge_corrections(executions: Sequence[IbExecution]) -> list[IbExecution]:
    """One execution per :func:`execution_key`, in first-seen order: the
    latest correction's values under the first version's id, so a
    correction replaces what it corrects instead of adding to it. A
    commission not reported for the correction yet keeps the earlier one."""
    merged: dict[str, IbExecution] = {}
    version: dict[str, int] = {}
    for e in executions:
        key = execution_key(e.exec_id)
        number = _correction(e.exec_id)
        known = merged.get(key)
        if known is not None and number < version[key]:
            continue
        latest = replace(e, exec_id=key)
        if known is not None and latest.commission is None and known.commission is not None:
            latest = replace(
                latest, commission=known.commission, commission_currency=known.commission_currency
            )
        merged[key] = latest
        version[key] = number
    return list(merged.values())


@dataclass(frozen=True)
class IbPosition:
    account: str
    contract: IbContract
    position: float
    avg_cost: float = 0.0


@dataclass(frozen=True)
class IbAccountValue:
    account: str
    tag: str
    value: str
    currency: str = ""


@dataclass(frozen=True)
class IbWhatIf:
    """IBKR's preview of an order (nothing was sent)."""

    init_margin_change: float | None
    maint_margin_change: float | None
    equity_with_loan_after: float | None
    commission: float | None
    commission_currency: str | None = None
    warning: str | None = None


@dataclass(frozen=True)
class IbSnapshot:
    """A market data snapshot. ``market_data_type`` is IBKR's: 1 live,
    2 frozen, 3 delayed, 4 delayed frozen."""

    con_id: int
    last: float | None
    bid: float | None
    ask: float | None
    time: datetime
    market_data_type: int = 1
    #: IBKR's halted tick (type 49): 0 trading, 1 a general halt, 2 a
    #: volatility pause. ``None`` when IBKR sent none.
    halted: float | None = None


@dataclass(frozen=True)
class IbShortability:
    """What IBKR says about shorting one contract (generic tick 236).

    ``indicator`` is IBKR's shortable value: above 2.5 easy to borrow,
    above 1.5 hard to borrow (a locate is needed), else not shortable.
    ``shares`` is how many shares IBKR can lend. ``None``: no answer."""

    con_id: int
    indicator: float | None
    shares: float | None = None


@dataclass(frozen=True)
class IbDepth:
    """One contract's order book: ``(price, size)`` per level, the best
    first. Both sides are empty when the login has no market depth for it."""

    con_id: int
    bids: tuple[tuple[float, float], ...]
    asks: tuple[tuple[float, float], ...]
    time: datetime


@dataclass(frozen=True)
class IbLinkStatus:
    """The session as the gateway reports it.

    ``link_ok`` is false between a 1100 (the gateway lost IBKR) and a 1101
    or 1102. ``competing`` is set by a 10197 (the same username logged in
    somewhere else, so quotes stop) until the server time is read or the
    session connects anew."""

    connected: bool
    link_ok: bool = True
    competing: bool = False
    last_error: tuple[int, str] | None = None
    #: How many times the session connected since it was built.
    connects: int = 0


@runtime_checkable
class IbClient(Protocol):
    """A blocking view of one IB Gateway session. Every call raises
    :class:`IbApiError`, :class:`IbConnectionError` or ``TimeoutError``."""

    def connect(self) -> None:
        """Open the session (a no-op when connected). Retries with backoff
        up to the client's deadline."""
        ...

    def disconnect(self) -> None: ...

    def status(self) -> IbLinkStatus: ...

    def managed_accounts(self) -> Sequence[str]: ...

    def server_time(self) -> datetime: ...

    def contract_details(self, query: IbContractQuery) -> Sequence[IbContractDetails]: ...

    def place_order(self, contract: IbContract, order: IbOrderRequest) -> IbTrade: ...

    def cancel_order(self, order_id: int) -> None: ...

    def global_cancel(self) -> None:
        """``reqGlobalCancel``: cancel every open order of the account,
        whichever client placed it."""
        ...

    def open_trades(self) -> Sequence[IbTrade]:
        """The open orders this client keeps in sync: its own, or every
        order when it is the gateway's master client."""
        ...

    def all_open_trades(self) -> Sequence[IbTrade]:
        """``reqAllOpenOrders``: a snapshot of every open order, whichever
        client placed it (roadmap 19.17)."""
        ...

    def completed_trades(self) -> Sequence[IbTrade]:
        """Orders completed in the current session (about a day back)."""
        ...

    def executions(self) -> Sequence[IbExecution]:
        """Executions of the current session (about a day back), with
        commissions where the report arrived."""
        ...

    def positions(self, account: str) -> Sequence[IbPosition]: ...

    def account_values(self, account: str) -> Sequence[IbAccountValue]: ...

    def what_if(self, contract: IbContract, order: IbOrderRequest) -> IbWhatIf: ...

    def snapshots(self, contracts: Sequence[IbContract]) -> Sequence[IbSnapshot]: ...


@runtime_checkable
class IbShortableClient(Protocol):
    """An ``IbClient`` that can also read the shortable ticks (roadmap
    19.3). A separate protocol, so a client without it still works for
    long-only accounts."""

    def shortability(self, contracts: Sequence[IbContract]) -> Sequence[IbShortability]: ...


@runtime_checkable
class IbDepthClient(Protocol):
    """An ``IbClient`` that can also read market depth (REQ-LEAD-TICK-5)."""

    def depth(self, contracts: Sequence[IbContract], levels: int) -> Sequence[IbDepth]: ...


@dataclass(frozen=True)
class IbOptionParams:
    """What ``reqSecDefOptParams`` lists for one underlying on one exchange:
    the expiries (``YYYYMMDD``) and strikes of a trading class."""

    exchange: str
    trading_class: str
    multiplier: str
    expirations: tuple[str, ...]
    strikes: tuple[float, ...]


@dataclass(frozen=True)
class IbOptionSnapshot:
    """A market data snapshot of one option, with IBKR's model Greeks.
    Greeks are per share: theta per day, vega per vol point. ``None``
    where IBKR sent nothing."""

    con_id: int
    bid: float | None
    ask: float | None
    last: float | None
    time: datetime
    volume: float | None = None
    open_interest: float | None = None
    iv: float | None = None
    delta: float | None = None
    gamma: float | None = None
    vega: float | None = None
    theta: float | None = None
    underlying_price: float | None = None
    market_data_type: int = 1


#: What happened to an option position at IBKR outside an order.
IbOptionEventKind = Literal["assignment", "exercise", "expiry"]


@dataclass(frozen=True)
class IbOptionEvent:
    """An assignment, exercise or expiry of an option position. ``quantity``
    is the signed position the event removed (negative: a short was
    assigned). Physical delivery moves ``quantity x multiplier`` shares at
    the strike."""

    event_id: str
    account: str
    contract: IbContract
    kind: IbOptionEventKind
    quantity: float
    time: datetime


@runtime_checkable
class IbOptionDataClient(Protocol):
    """An ``IbClient`` that can read option chains and option quotes with
    Greeks (roadmap 17.8). Needs IBKR's OPRA market data for live quotes."""

    def option_params(self, symbol: str, underlying_con_id: int) -> Sequence[IbOptionParams]: ...

    def option_snapshots(self, contracts: Sequence[IbContract]) -> Sequence[IbOptionSnapshot]: ...


@runtime_checkable
class IbOptionEventClient(Protocol):
    """A source of option assignments, exercises and expiries (roadmap
    17.8): the Flex statement's ``OptionEAE`` rows in production, the fake
    gateway in tests."""

    def option_events(self) -> Sequence[IbOptionEvent]: ...


@dataclass(frozen=True)
class IbEndpoint:
    """Where a client connects: a gateway and the process's API client id."""

    host: str
    port: int
    client_id: int
    connect_timeout: float = 5.0
    request_timeout: float = 10.0
    #: Seconds a quote snapshot may take: IBKR ends one with missing ticks
    #: about 11 seconds after the request.
    snapshot_timeout: float = 13.0
    #: Reconnect attempts stop at this many seconds after the first failure.
    reconnect_deadline: float = 60.0
    readonly: bool = False
