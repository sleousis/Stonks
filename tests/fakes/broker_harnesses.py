"""One harness per broker adapter for the conformance suite (REQ-LEAD-BRK-1
to -3). Each drives the real adapter against its fake, so every case runs
the adapter's own code and the fake plays the broker.

A harness names the cases its broker cannot show, with the reason
(``unsupported``), and the cases where the broker ends in another ledger
state on purpose (``differs``). Everything else must end exactly as the
suite expects.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import requests

from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Order, Portfolio
from stonks.execution.brokers.alpaca import AlpacaBroker
from stonks.execution.brokers.crypto.account import CryptoAccount
from stonks.execution.brokers.crypto.broker import CryptoBroker
from stonks.execution.brokers.crypto.library import LibraryClient
from stonks.execution.brokers.crypto.profiles.kraken import KrakenProfile
from stonks.execution.brokers.etoro.account import EtoroAccount
from stonks.execution.brokers.etoro.broker import EtoroBroker, request_id
from stonks.execution.brokers.etoro.client import EtoroClient
from stonks.execution.brokers.etoro.instruments import InstrumentCatalog
from stonks.execution.brokers.etoro.settings import EtoroConfig
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from tests.fakes.etoro_server import API_KEY, USER_KEY, FakeEtoro
from tests.fakes.ib_gateway import T0 as IB_T0
from tests.fakes.ib_gateway import FakeIbGateway
from tests.fakes.kraken_server import API_KEY as KRAKEN_KEY
from tests.fakes.kraken_server import PRIVATE_KEY as KRAKEN_PRIVATE_KEY
from tests.fakes.kraken_server import FakeKraken

TICKER = "AAPL.US"
QUANTITY = 10.0


@dataclass
class Harness:
    """What the suite asks of each adapter. Subclasses fill in the hooks."""

    name: str = ""
    #: case -> why this broker cannot show it
    unsupported: dict[str, str] = field(default_factory=dict)
    #: case -> (the ledger state it ends in instead, why)
    differs: dict[str, tuple[str, str]] = field(default_factory=dict)
    #: the moment reconciliation runs at
    now: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def broker(self) -> Any:
        raise NotImplementedError

    def order(self, client_id: str) -> Order:
        return Order(
            client_id=client_id, ticker=TICKER, side="buy", quantity=QUANTITY, decision_price=100.0
        )

    def before_place(self, case: str) -> None:
        """Script the broker before the order goes out (``partial_fill``
        at a broker that decides the partial fill when it takes the order)."""

    def fill(self, client_id: str) -> tuple[float, float]:
        """The broker fills the whole working order. Returns quantity and price."""
        raise NotImplementedError

    def partial_fill(self, client_id: str) -> tuple[float, float]:
        raise NotImplementedError

    def reject_next(self) -> None:
        raise NotImplementedError

    def break_login(self) -> None:
        raise NotImplementedError

    def heal_login(self) -> None:
        raise NotImplementedError

    def rate_limit_next(self) -> None:
        raise NotImplementedError

    def restart(self) -> None:
        """A crash and a fresh process (and a broker side restart where the
        fake has one). Nothing kept in the old adapter survives."""
        raise NotImplementedError

    def lose_next_reply(self) -> None:
        """The next order reaches the broker but its answer never comes back."""
        raise NotImplementedError

    def time_out_next(self) -> None:
        """The next send times out before anything is known."""
        raise NotImplementedError

    def sent(self, client_id: str) -> int:
        """How many orders the broker holds for ``client_id``."""
        raise NotImplementedError

    def held(self) -> int:
        """How many orders the broker holds in all, under any id. A broker
        that drops a repeated id (Alpaca, eToro) never shows two orders under
        one, so an adapter that made up a new id for a retry shows only
        here."""
        raise NotImplementedError


# ---- Interactive Brokers -----------------------------------------------------------


@dataclass
class IbkrHarness(Harness):
    name: str = "ibkr"
    gw: FakeIbGateway = field(default_factory=FakeIbGateway)
    _broker: IbkrBroker | None = None

    def __post_init__(self) -> None:
        self.now = IB_T0
        self.unsupported = {
            "rate_limit": (
                "the gateway session paces every request itself, so IBKR never answers an "
                "order with a rate limit"
            ),
        }
        self._broker = IbkrBroker(self.gw, mode="paper")

    @property
    def broker(self) -> IbkrBroker:
        assert self._broker is not None
        return self._broker

    def _ref(self, client_id: str) -> str:
        return self.broker.broker_ref(client_id)

    def fill(self, client_id: str) -> tuple[float, float]:
        trade = self.gw.trade(self._ref(client_id))
        left = trade.total_quantity - trade.filled
        self.gw.fill(self._ref(client_id), left, 100.0)
        return QUANTITY, 100.0

    def partial_fill(self, client_id: str) -> tuple[float, float]:
        self.gw.fill(self._ref(client_id), 4, 100.0)
        return 4.0, 100.0

    def reject_next(self) -> None:
        self.gw.reject_next = (201, "Order rejected - reason: not enough buying power")

    def break_login(self) -> None:
        self.gw.drop()
        self.gw.connect_failures = 1_000
        self._broker = IbkrBroker(self.gw, mode="paper")

    def heal_login(self) -> None:
        self.gw.connect_failures = 0

    def restart(self) -> None:
        self.gw.restart()
        self._broker = IbkrBroker(self.gw, mode="paper")

    def lose_next_reply(self) -> None:
        self.gw.submit_fault = "disconnect_after"

    def time_out_next(self) -> None:
        self.gw.submit_fault = "disconnect_before"

    def sent(self, client_id: str) -> int:
        return self.gw.sent_count(self._ref(client_id))

    def held(self) -> int:
        return len(self.gw.sent)


# ---- eToro -------------------------------------------------------------------------


@dataclass
class EtoroHarness(Harness):
    name: str = "etoro"
    fake: FakeEtoro = field(default_factory=lambda: FakeEtoro(fill_mode="wait"))
    _broker: EtoroBroker | None = None

    def __post_init__(self) -> None:
        self.differs = {
            "partial_fill": (
                "cancelled",
                "eToro ends a partly filled order: the part it could not fill is cancelled",
            ),
        }
        self._broker = self._new()

    def _new(self) -> EtoroBroker:
        client = EtoroClient(EtoroConfig(), api_key=API_KEY, user_key=USER_KEY,
                             transport=self.fake.transport(), sleep=lambda s: None)  # fmt: skip
        return EtoroBroker(
            EtoroAccount(client, self.fake.env), InstrumentCatalog(), account_id="demo-4242"
        )

    @property
    def broker(self) -> EtoroBroker:
        assert self._broker is not None
        return self._broker

    def _order_id(self, client_id: str) -> int:
        ref = request_id(client_id)
        return next(o["orderId"] for o in self.fake.orders.values() if o["referenceId"] == ref)

    def before_place(self, case: str) -> None:
        if case == "partial_fill":
            self.fake.fill_mode = "partial"

    def fill(self, client_id: str) -> tuple[float, float]:
        self.fake.release(self._order_id(client_id))
        return QUANTITY, self.fake.instruments[1001].ask

    def partial_fill(self, client_id: str) -> tuple[float, float]:
        # the fake filled half when it took the order
        return QUANTITY / 2, self.fake.instruments[1001].ask

    def reject_next(self) -> None:
        self.fake.fill_mode = "reject"

    def break_login(self) -> None:
        self.fake.user_key = "a-key-that-was-revoked"

    def heal_login(self) -> None:
        self.fake.user_key = USER_KEY

    def rate_limit_next(self) -> None:
        self.fake.queue("/api/v2/trading/execution/demo/orders", 429, {"Retry-After": "1"})

    def restart(self) -> None:
        self._broker = self._new()

    def lose_next_reply(self) -> None:
        fake = self.fake
        handle = fake.handle

        def lost(request: Any) -> Any:
            answer = handle(request)
            if request.method == "POST" and request.url.path.endswith("/orders"):
                fake.handle = handle  # type: ignore[method-assign]
                return type(answer)(504, json={"errorCode": 504})
            return answer

        fake.handle = lost  # type: ignore[method-assign]
        # the transport reads ``fake.handle`` when built: a fresh adapter
        # picks the scripted handler up
        self._broker = self._new()

    def time_out_next(self) -> None:
        self.fake.queue("/api/v2/trading/execution/demo/orders", 504)

    def sent(self, client_id: str) -> int:
        ref = request_id(client_id)
        return sum(1 for o in self.fake.orders.values() if o["referenceId"] == ref)

    def held(self) -> int:
        return len(self.fake.orders)


# ---- Kraken ------------------------------------------------------------------------


@dataclass
class KrakenHarness(Harness):
    name: str = "kraken"
    fake: FakeKraken = field(default_factory=lambda: FakeKraken(fill_mode="rest"))
    _broker: CryptoBroker | None = None

    def __post_init__(self) -> None:
        self.differs = {
            "rate_limit": (
                "rejected",
                "Kraken takes no order it rate limits, and the adapter leaves the next try to "
                "the next trading run instead of sending again by itself",
            ),
        }
        self._broker = self._new()

    def _new(self) -> CryptoBroker:
        keys = {"api_key": KRAKEN_KEY, "private_key": KRAKEN_PRIVATE_KEY}
        client = LibraryClient(KrakenProfile(), keys, transport=self.fake)
        return CryptoBroker(CryptoAccount(client, "EUR"), account_id="kraken-1")

    @property
    def broker(self) -> CryptoBroker:
        assert self._broker is not None
        return self._broker

    def order(self, client_id: str) -> Order:
        return Order(client_id=client_id, ticker="BTC-EUR.CC", side="buy", quantity=0.01,
                     decision_price=50_000.0)  # fmt: skip

    def _orders(self, client_id: str) -> list[str]:
        ref = KrakenProfile().order_ref(client_id)
        return [txid for txid, o in self.fake.orders.items() if o["cl_ord_id"] == ref]

    def fill(self, client_id: str) -> tuple[float, float]:
        (txid,) = self._orders(client_id)
        self.fake.fill(txid, 0.01, 50_000.0)
        return 0.01, 50_000.0

    def partial_fill(self, client_id: str) -> tuple[float, float]:
        (txid,) = self._orders(client_id)
        self.fake.fill(txid, 0.004, 50_000.0)
        return 0.004, 50_000.0

    def reject_next(self) -> None:
        self.fake.script["AddOrder"].append("EOrder:Insufficient funds")

    def break_login(self) -> None:
        self.fake.revoked = True

    def heal_login(self) -> None:
        self.fake.revoked = False

    def rate_limit_next(self) -> None:
        self.fake.script["AddOrder"].append("EOrder:Rate limit exceeded")

    def restart(self) -> None:
        self._broker = self._new()

    def lose_next_reply(self) -> None:
        self.fake.lose_answers = True

    def time_out_next(self) -> None:
        self.fake.script["AddOrder"].append(requests.ConnectTimeout("connect timeout"))

    def sent(self, client_id: str) -> int:
        return len(self._orders(client_id))

    def held(self) -> int:
        return len(self.fake.orders)


# ---- Alpaca ------------------------------------------------------------------------


def _alpaca_fake() -> Any:
    from tests.unit.test_alpaca_broker import FakeClient

    return FakeClient()


@dataclass
class AlpacaHarness(Harness):
    name: str = "alpaca"
    client: Any = field(default_factory=_alpaca_fake)
    _broker: AlpacaBroker | None = None

    def __post_init__(self) -> None:
        self._broker = self._new()

    def _new(self) -> AlpacaBroker:
        return AlpacaBroker(self.client, max_retries=2, retry_backoff_seconds=0.0,
                            sleep=lambda s: None)  # fmt: skip

    @property
    def broker(self) -> AlpacaBroker:
        assert self._broker is not None
        return self._broker

    def _set(self, client_id: str, status: str, qty: float, price: float) -> None:
        self.client.orders[client_id].update(
            status=status, filled_qty=str(qty), filled_avg_price=str(price)
        )

    def fill(self, client_id: str) -> tuple[float, float]:
        self._set(client_id, "filled", QUANTITY, 100.0)
        return QUANTITY, 100.0

    def partial_fill(self, client_id: str) -> tuple[float, float]:
        self._set(client_id, "partially_filled", 4.0, 100.0)
        return 4.0, 100.0

    def reject_next(self) -> None:
        from tests.unit.test_alpaca_broker import api_error

        self.client.submit_errors.append(api_error(422, 42210000, "order rejected"))

    def break_login(self) -> None:
        from tests.unit.test_alpaca_broker import api_error

        self.client.get_errors.extend([api_error(401, 40110000, "unauthorized")] * 3)

    def heal_login(self) -> None:
        self.client.get_errors.clear()

    def rate_limit_next(self) -> None:
        from tests.unit.test_alpaca_broker import api_error

        self.client.submit_errors.append(api_error(429, message="rate limit"))

    def restart(self) -> None:
        self._broker = self._new()

    def lose_next_reply(self) -> None:
        client = self.client
        submit = type(client).submit_order

        def lost(order_data: Any) -> Any:
            submit(client, order_data)
            client.submit_order = lambda data: submit(client, data)
            raise requests.Timeout("read timeout")

        client.submit_order = lost

    def time_out_next(self) -> None:
        self.client.submit_errors.extend([requests.Timeout("connect timeout")] * 3)

    def sent(self, client_id: str) -> int:
        return 1 if client_id in self.client.orders else 0

    def held(self) -> int:
        return len(self.client.orders)


# ---- the simulated broker ----------------------------------------------------------


@dataclass
class SimulatedHarness(Harness):
    name: str = "simulated"
    _broker: SimulatedBroker | None = None

    def __post_init__(self) -> None:
        memory = "the simulated broker lives in memory: it has no login, no rate limit, no restart"
        no_states = (
            "the simulated broker fills an order at once and keeps no order states, so the "
            "kill switch has nothing to cancel there"
        )
        self.unsupported = {
            "partial_fill": "the simulated broker reports completed fills only",
            "rejection": "the simulated broker leaves an order it cannot fill unfilled",
            "cancel": no_states,
            "cancel_races_fill": no_states,
            "login_error": memory,
            "rate_limit": memory,
            "restart_with_open_orders": memory,
        }
        self._broker = SimulatedBroker(portfolio=Portfolio(cash=1_000_000.0))
        self._broker.set_prices({TICKER: 100.0}, date(2026, 9, 28))

    @property
    def broker(self) -> SimulatedBroker:
        assert self._broker is not None
        return self._broker

    def fill(self, client_id: str) -> tuple[float, float]:
        # a market order fills when it is placed
        return QUANTITY, 100.0

    def sent(self, client_id: str) -> int:
        return sum(1 for f in self.broker.reconcile() if f.order_client_id == client_id)

    def held(self) -> int:
        return len(self.broker.reconcile())


def harnesses() -> dict[str, Callable[[], Harness]]:
    """A fresh harness per adapter name."""
    return {
        "ibkr": IbkrHarness,
        "etoro": EtoroHarness,
        "kraken": KrakenHarness,
        "alpaca": AlpacaHarness,
        "simulated": SimulatedHarness,
    }
