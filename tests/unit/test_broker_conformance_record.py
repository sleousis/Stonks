"""The record of adapters that passed the broker checks, and the gate it
sets for each route (REQ-LEAD-BRK-1 and -5)."""

from __future__ import annotations

import pytest

from stonks.execution.brokers import conformance as c
from stonks.execution.brokers.base import LiveTradingRefusedError


def test_a_route_trades_only_with_a_current_record():
    passed = c.build_record(["ibkr"], "2026-12-15")
    assert c._gate("ibkr", passed) == c.RouteGate("ibkr", True)
    # another adapter is not in the record
    assert c._gate("etoro", passed) == c.RouteGate("etoro", False, c.NOT_PASSED)
    # the code changed since it passed
    stale = c.ConformanceRecord(c.CASES, {"ibkr": c.AdapterRecord("0" * 64, "2026-12-15")})
    assert c._gate("ibkr", stale).reason == c.NOT_PASSED
    # the suite gained a case it never ran
    fewer = c.ConformanceRecord(c.CASES[:-1], passed.adapters)
    assert not c._gate("ibkr", fewer).may_trade
    # an adapter the suite does not know
    assert c._gate("saxo", passed) == c.RouteGate("saxo", False, c.NOT_IN_SUITE)


def test_a_record_round_trips_and_a_broken_one_lets_nothing_trade(tmp_path):
    record = c.build_record(["alpaca", "ibkr"], "2026-12-15")
    path = tmp_path / "conformance.json"
    path.write_text(record.to_json(), encoding="utf-8")
    assert c.load_record(path) == record
    path.write_text("{not json", encoding="utf-8")
    assert c.load_record(path) == c.ConformanceRecord((), {})
    assert c.load_record(tmp_path / "missing.json").adapters == {}


def test_the_hash_ignores_line_ends(tmp_path, monkeypatch):
    pkg = tmp_path / "stonks"
    (pkg / "x").mkdir(parents=True)
    monkeypatch.setattr(c, "_PACKAGE", pkg)
    monkeypatch.setitem(c.ADAPTER_SOURCES, "demo", ("x",))
    (pkg / "x" / "a.py").write_bytes(b"one\r\ntwo\r\n")
    windows = c.source_hash("demo")
    (pkg / "x" / "a.py").write_bytes(b"one\ntwo\n")
    assert c.source_hash("demo") == windows
    (pkg / "x" / "a.py").write_bytes(b"one\ntwo!\n")
    assert c.source_hash("demo") != windows


def test_registered_adapters_name_every_route_that_can_trade():
    names = c.registered_adapters()
    assert {"simulated", "alpaca", "ibkr", "etoro", "kraken"} <= set(names)
    # test doubles move no money and are left out
    assert not any(n.startswith("provider:fake") for n in names)


def test_test_doubles_pass_and_unknown_providers_only_read():
    assert c.provider_gate("fake_trading").may_trade
    assert c.provider_gate("trading212") == c.RouteGate(None, False, c.NOT_IN_SUITE)


def test_the_installed_routes_pass():
    for adapter in ("simulated", "alpaca", "ibkr", "etoro", "kraken"):
        assert c.route_gate(adapter).may_trade, adapter


class _Broker:
    def __init__(self):
        self.sent, self.cancelled = [], []

    def place_order(self, order):
        self.sent.append(order)

    def cancel_order(self, client_id):
        self.cancelled.append(client_id)
        return True


@pytest.mark.parametrize("live", [True, False])
def test_real_money_is_refused_through_an_adapter_that_has_not_passed(monkeypatch, tmp_path, live):
    from stonks.config import Settings
    from stonks.core.types import Order, Portfolio
    from stonks.execution.brokers import make_broker
    from stonks.execution.brokers.alpaca import AlpacaBroker

    inner = _Broker()
    monkeypatch.setattr(AlpacaBroker, "connect", classmethod(lambda cls, *a, **k: inner))
    monkeypatch.setattr(c, "route_gate", lambda name: c.RouteGate(name, False, c.NOT_PASSED))
    settings = Settings()
    settings.state.path = tmp_path / "state.sqlite"
    settings.brokers.kind = "alpaca"
    settings.brokers.alpaca.paper = not live
    settings.brokers.alpaca.allow_live = live
    broker = make_broker(settings, Portfolio(cash=0.0))
    sell = Order(client_id="c1", ticker="AAPL.US", side="sell", quantity=1.0)
    if live:
        with pytest.raises(LiveTradingRefusedError, match="broker checks"):
            broker.place_order(sell)
        assert inner.sent == []
    else:  # paper money may exercise a changed adapter
        broker.place_order(sell)
        assert inner.sent == [sell]
    # a kill switch still reaches the orders resting there
    assert broker.cancel_order("c1") and inner.cancelled == ["c1"]


def test_the_guard_covers_option_combos_and_leaves_a_proven_route_alone():
    class Combo(_Broker):
        def place_combo(self, combo):
            self.sent.append(combo)

        def prefund(self, orders, group_id):
            self.sent.append(group_id)

    proven = Combo()
    assert c.guard_route(proven, c.RouteGate("ibkr", True)) is proven
    proven.place_combo("legs")
    stale = c.guard_route(Combo(), c.RouteGate("ibkr", False, c.NOT_PASSED))
    with pytest.raises(LiveTradingRefusedError):
        stale.place_combo("legs")
    # changing money for a plan's buys is an order at the broker as well
    with pytest.raises(LiveTradingRefusedError):
        stale.prefund([], "plan-1")
    assert stale.sent == []


def test_trading_212_never_trades_on_its_own():
    """REQ-LEAD-BRK-7: a direct link or an aggregator's account at Trading
    212 only reads, and the reason names its terms."""
    from typing import ClassVar

    from stonks.connections.base import Capability
    from stonks.connections.route_gate import offered, read_only_reason
    from stonks.connections.route_policy import refused_trading
    from stonks.connections.settings import ConnectionsConfig

    assert refused_trading("snaptrade", "Trading 212 Invest") is not None
    assert refused_trading("trading212") is not None
    assert refused_trading("ibkr", "Interactive Brokers") is None
    assert refused_trading(None, "") is None

    class Direct:
        provider = "trading212"
        display_name = "Trading 212"
        capabilities: ClassVar = frozenset({Capability.READ_POSITIONS, Capability.TRADE})

        @classmethod
        def capabilities_for(cls, config):
            return cls.capabilities

    config = ConnectionsConfig()
    assert offered(Direct, config) == frozenset({Capability.READ_POSITIONS})  # type: ignore[arg-type]
    reason = read_only_reason(Direct, config)  # type: ignore[arg-type]
    assert (
        reason is not None and "4.2(a), 6.2 and 6.3" in reason and "never places orders" in reason
    )


def test_every_read_only_reason_has_console_text_and_greek():
    """The console shows the server's reason as it is, so each sentence is
    marked in the console and has a Greek text (REQ-QUAL-I18N-9)."""
    import json
    from pathlib import Path

    from stonks.connections.route_policy import TRADING_REFUSED

    root = Path(__file__).resolve().parents[2] / "web" / "src" / "app"
    labels = (root / "pages" / "connections" / "connection-labels.ts").read_text(encoding="utf-8")
    greek = json.loads((root / "core" / "i18n" / "el.json").read_text(encoding="utf-8"))
    for reason in (c.NOT_IN_SUITE, c.NOT_PASSED, *(r.reason for r in TRADING_REFUSED)):
        assert reason.replace("'", "\\'") in labels or reason in labels, reason
        assert greek.get(reason), reason
