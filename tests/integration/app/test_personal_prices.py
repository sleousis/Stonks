"""Live prices from a person's own broker login (REQ-LEAD-LIVE-8): theirs
alone, read only, in memory, in the unit the lake quotes in."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from stonks.app.context import AppContext
from stonks.app.personal_prices import RETRY_AFTER, PersonalPrices
from stonks.core.clock import FakeClock
from stonks.execution.brokers.base import BrokerUnavailableError, Quote
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.brokers.ibkr.client import IbSnapshot
from stonks.execution.brokers.ibkr.factory import endpoint_for
from stonks.execution.brokers.ibkr.settings import IbkrGatewayConfig
from tests.fakes.ib_gateway import AAPL, FakeIbGateway

#: A Monday, with London and New York open.
OPEN = datetime(2026, 9, 28, 14, 30, tzinfo=UTC)


def gateway(owner=None, mode="live", claimable=False) -> IbkrGatewayConfig:
    return IbkrGatewayConfig(host="gw", port=4003, mode=mode, owner=owner, claimable=claimable)


class Broker:
    """A gateway that answers ``prices`` and remembers what it was asked."""

    def __init__(self, prices, clock, delayed=False):
        self.prices, self.clock, self.delayed = prices, clock, delayed
        self.asked: list[list[str]] = []
        self.closed = threading.Event()
        self.error: Exception | None = None

    def quotes(self, tickers):
        self.asked.append(list(tickers))
        if self.error is not None:
            raise self.error
        at = self.clock.now()
        return {
            t: Quote(t, self.prices[t], None, None, at, self.delayed)
            for t in tickers
            if t in self.prices
        }

    def close(self):
        self.closed.set()


def until(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError("it did not happen in time")


class Desk:
    def __init__(self, settings, broker, clock):
        settings.brokers.ibkr.gateways = {
            "shared": gateway(),
            "spare": gateway(claimable=True),
            "bobs": gateway("u_bob"),
        }
        settings.streaming.ibkr.poll_seconds = 0.5
        self.open: dict[str, set[str]] = {}
        self.connected: list[str] = []
        self.clock = clock

        def connect(name):
            self.connected.append(name)
            return broker

        self.prices = PersonalPrices(
            AppContext(settings),
            lambda user: self.open.get(user, set()),
            connect=connect,
            clock=clock,
        )


@pytest.fixture
def clock():
    return FakeClock(OPEN)


@pytest.fixture
def broker(clock):
    return Broker({"UP.US": 201.5, "FLAT.US": 50.25}, clock)


@pytest.fixture
def desk(settings, seeded, broker, clock):
    d = Desk(settings, broker, clock)
    yield d
    d.prices.stop()


def test_their_own_login_gives_them_prices_and_nobody_else(desk, broker):
    desk.open["u_bob"] = {"UP.US"}
    desk.prices.look("u_bob")
    until(lambda: desk.prices.board("u_bob").get("UP.US"))
    price = desk.prices.board("u_bob").get("UP.US")
    assert (price.price, price.source, price.coverage) == (201.5, "ibkr", "full")
    assert desk.connected == ["bobs"] and broker.asked[0] == ["UP.US"]
    # the admin's shared gateway and the spare one are nobody's own
    for other in ("u_alice", "u_admin"):
        desk.open[other] = {"UP.US"}
        desk.prices.look(other)
        assert desk.prices.board(other) is None and desk.prices.gateway_of(other) is None
    assert desk.connected == ["bobs"]


def test_the_login_is_free_again_when_they_leave(desk, broker):
    desk.open["u_bob"] = {"UP.US"}
    desk.prices.look("u_bob")
    until(lambda: broker.asked)
    desk.open["u_bob"] = set()
    assert broker.closed.wait(10)
    until(lambda: desk.prices.board("u_bob").get("UP.US") is None)


def test_a_gateway_that_does_not_answer_is_left_alone_for_a_minute(desk, broker):
    broker.error = BrokerUnavailableError("down")
    desk.open["u_bob"] = {"UP.US"}
    desk.prices.look("u_bob")
    assert broker.closed.wait(10)
    until(lambda: "u_bob" in desk.prices._retry_at)
    desk.prices.look("u_bob")
    assert desk.connected == ["bobs"]
    broker.error = None
    desk.clock.advance(RETRY_AFTER + timedelta(seconds=1))
    until(lambda: not desk.prices._readers["u_bob"].thread.is_alive())
    desk.prices.look("u_bob")
    until(lambda: desk.prices.board("u_bob").get("UP.US"))
    assert desk.connected == ["bobs", "bobs"]


def test_a_closed_market_and_delayed_quotes_are_never_live(settings, seeded, broker, clock):
    clock.set(datetime(2026, 9, 28, 23, 0, tzinfo=UTC))
    desk = Desk(settings, broker, clock)
    from stonks.streaming.feed import LivePriceBoard

    board = LivePriceBoard()
    desk.prices._poll(broker, ["UP.US"], board)
    assert broker.asked == [] and board.get("UP.US") is None
    clock.set(OPEN)
    broker.delayed = True
    desk.prices._poll(broker, ["UP.US"], board)
    assert board.get("UP.US") is None


def test_the_broker_s_pounds_become_the_lake_s_pence(settings, seeded, clock):
    from stonks.streaming.feed import LivePriceBoard

    broker = Broker({"GSK.LSE": 19.11}, clock)
    desk = Desk(settings, broker, clock)
    with AppContext(settings).lake() as lake:
        lake.con.execute(
            "INSERT INTO instruments (id, asset_class, currency) VALUES ('GSK.LSE', 'equity', 'GBX')"
        )
    board = LivePriceBoard()
    desk.prices._poll(broker, ["GSK.LSE"], board)
    assert board.get("GSK.LSE").price == pytest.approx(1911)


def test_nothing_of_it_reaches_the_lake(desk, broker, settings):
    desk.open["u_bob"] = {"UP.US"}
    with AppContext(settings).lake() as lake:
        before = lake.sql("SELECT count(*) AS n, max(timestamp) AS t FROM bars").to_dict("records")
    desk.prices.look("u_bob")
    until(lambda: desk.prices.board("u_bob").get("UP.US"))
    desk.prices.stop()
    with AppContext(settings).lake() as lake:
        after = lake.sql("SELECT count(*) AS n, max(timestamp) AS t FROM bars").to_dict("records")
        streamed = lake.sql("SELECT count(*) AS n FROM stream_bars").to_dict("records")
    assert after == before and streamed == [{"n": 0}]


def test_over_the_broker_adapter_and_a_simulated_gateway(settings, seeded, clock):
    """The same through the real adapter: a simulated IBKR gateway, read only."""
    from stonks.streaming.feed import LivePriceBoard

    gw = FakeIbGateway()
    con = AAPL.contract.con_id
    gw.snapshot_data = {con: IbSnapshot(con, 201.0, 200.9, 201.1, OPEN, 1)}
    broker = IbkrBroker(gw, mode="paper")
    desk = Desk(settings, broker, clock)
    board = LivePriceBoard()
    desk.prices._poll(broker, ["AAPL.US"], board)
    assert board.get("AAPL.US").price == 201.0
    assert endpoint_for(settings.brokers.ibkr, gateway("u_bob"), "stream").readonly
