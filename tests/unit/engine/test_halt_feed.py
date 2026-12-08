"""Exchange halts from the broker's feed into the engine's halt table
(owner decision ADV8, REQ-ADV-ENGINE-8). The stale-data gate stays the
second guard."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.core.clock import FakeClock
from stonks.engine.halt_feed import (
    HaltFeed,
    HaltStatus,
    IbkrHaltFeed,
    apply_statuses,
    poll_feed,
)
from stonks.engine.sessions import NO_HALTS, HaltTable, TradingHalt
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.brokers.ibkr.client import IbSnapshot
from stonks.execution.brokers.ibkr.contracts import ContractResolver, SqliteContractCache
from stonks.store.state import SqliteState
from tests.fakes.ib_gateway import AAPL, MSFT, T0, FakeIbGateway

AT = datetime(2026, 9, 28, 14, 0, tzinfo=UTC)


def test_a_halted_ticker_gets_a_halt_from_now():
    table, started, ended = apply_statuses(
        NO_HALTS, {"AAPL.US": HaltStatus("AAPL.US", True, "luld")}, AT
    )
    halt = table.active("AAPL.US", AT)
    assert halt is not None and halt.reason == "luld" and halt.end is None
    assert (started, ended) == (["AAPL.US"], [])


def test_trading_again_ends_the_feed_halt_and_keeps_others():
    table = HaltTable(
        [
            TradingHalt("AAPL.US", AT - timedelta(minutes=5), None, "luld"),
            TradingHalt("MSFT.US", AT - timedelta(minutes=5), None, "stale"),
        ]
    )
    later = AT + timedelta(minutes=1)
    table, started, ended = apply_statuses(
        table,
        {
            "AAPL.US": HaltStatus("AAPL.US", False),
            "MSFT.US": HaltStatus("MSFT.US", False),
        },
        later,
    )
    assert table.active("AAPL.US", later) is None
    assert table.active("MSFT.US", later) is not None  # not the feed's to end
    assert (started, ended) == ([], ["AAPL.US"])


def test_no_answer_changes_nothing():
    table, started, ended = apply_statuses(NO_HALTS, {"A.US": HaltStatus("A.US", None)}, AT)
    assert len(table) == 0 and not started and not ended


def test_a_failing_feed_keeps_the_table():
    class Broken(HaltFeed):
        def statuses(self, tickers):
            raise ConnectionError("gateway gone")

    assert poll_feed(Broken(), NO_HALTS, ["A.US"], AT) is NO_HALTS


def test_ibkr_halted_tick_values_map_to_halts():
    feed = IbkrHaltFeed(lambda tickers: {"A.US": 0.0, "B.US": 1.0, "C.US": 2.0, "D.US": None})
    got = feed.statuses(["A.US", "B.US", "C.US", "D.US"])
    assert got["A.US"].halted is False
    assert (got["B.US"].halted, got["B.US"].reason) == (True, "exchange")
    assert (got["C.US"].halted, got["C.US"].reason) == (True, "luld")
    assert got["D.US"].halted is None


def test_the_ibkr_broker_reads_the_halted_tick(tmp_path):
    gw = FakeIbGateway()
    with SqliteState(tmp_path / "s.sqlite") as state:
        state.migrate()
        resolver = ContractResolver(gw, cache=SqliteContractCache(state), clock=FakeClock(T0))
        broker = IbkrBroker(gw, mode="paper", resolver=resolver, clock=FakeClock(T0))
        gw.snapshot_data[AAPL.contract.con_id] = IbSnapshot(
            con_id=AAPL.contract.con_id, last=200.0, bid=None, ask=None, time=T0, halted=2.0
        )
        gw.snapshot_data[MSFT.contract.con_id] = IbSnapshot(
            con_id=MSFT.contract.con_id, last=400.0, bid=None, ask=None, time=T0, halted=0.0
        )
        assert broker.halted(["AAPL.US", "MSFT.US"]) == {"AAPL.US": 2.0, "MSFT.US": 0.0}
        table = poll_feed(IbkrHaltFeed(broker.halted), NO_HALTS, ["AAPL.US", "MSFT.US"], AT)
    assert table.active("AAPL.US", AT) is not None
    assert table.active("MSFT.US", AT) is None


def test_the_engine_uses_the_feed_of_an_ibkr_book():
    from types import SimpleNamespace

    from stonks.engine.process import broker_halt_feed

    sim = SimpleNamespace(broker=None)
    ib = SimpleNamespace(broker=SimpleNamespace(halted=lambda t: {}))
    assert broker_halt_feed([sim]) is None  # type: ignore[list-item]
    assert isinstance(broker_halt_feed([sim, ib]), IbkrHaltFeed)  # type: ignore[list-item]
