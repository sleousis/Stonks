"""Settings onto an ``IbkrBroker`` (roadmap 19.2)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stonks.core.clock import FixedClock
from stonks.execution.brokers.base import BrokerError, OrderRejectedError
from stonks.execution.brokers.ibkr.contracts import MemoryContractCache, SqliteContractCache
from stonks.execution.brokers.ibkr.factory import (
    connect_ibkr,
    endpoint_for,
    order_ref_lookup,
    pick_gateway,
)
from stonks.execution.brokers.ibkr.settings import IbkrBrokerConfig
from stonks.store.lake import DuckDBLake
from tests.fakes.ib_gateway import FakeIbGateway
from tests.unit.test_fx_conversion import eur_gateway, stock_buy

CONFIG = IbkrBrokerConfig(
    allow_live=True,
    gateways={
        "paper": {"host": "gw-p", "port": 4004, "mode": "paper", "portfolios": ["pf_a"]},
        "live": {
            "host": "gw-l",
            "port": 4003,
            "mode": "live",
            "portfolios": ["pf_b"],
            "account_id": "U1",
        },
    },
)


def test_pick_gateway():
    assert pick_gateway(CONFIG, gateway="live")[0] == "live"
    assert pick_gateway(CONFIG, portfolio_id="pf_a")[0] == "paper"
    with pytest.raises(BrokerError, match="named"):
        pick_gateway(CONFIG, gateway="nope")
    with pytest.raises(BrokerError, match="none lists"):
        pick_gateway(CONFIG, portfolio_id="pf_z")
    with pytest.raises(BrokerError, match="no IB Gateway"):
        pick_gateway(IbkrBrokerConfig())
    one = IbkrBrokerConfig(gateways={"p": {"host": "h", "port": 1, "mode": "paper"}})
    assert pick_gateway(one, portfolio_id="anything")[0] == "p"


def test_endpoint_uses_the_role_client_id():
    _, gw = pick_gateway(CONFIG, gateway="paper")
    assert endpoint_for(CONFIG, gw, "tick").client_id == 11
    assert endpoint_for(CONFIG, gw, "sync").client_id == 12
    health = endpoint_for(CONFIG, gw, "health")
    assert (health.client_id, health.readonly, health.host, health.port) == (13, True, "gw-p", 4004)
    assert (health.connect_timeout, health.reconnect_deadline) == (2.0, 0.0)


def test_connect_ibkr_wires_the_gateway_settings(state):
    seen = []

    def factory(endpoint):
        seen.append(endpoint)
        return FakeIbGateway(["U1"])

    broker = connect_ibkr(CONFIG, portfolio_id="pf_b", state=state, client_factory=factory)
    assert seen[0].port == 4003
    assert (broker.mode, broker.expected_account, broker.allow_live) == ("live", "U1", True)
    assert isinstance(broker.resolver.cache, SqliteContractCache)
    assert broker.account_id == "U1"

    memory = connect_ibkr(CONFIG, gateway="paper", client_factory=lambda e: FakeIbGateway())
    assert isinstance(memory.resolver.cache, MemoryContractCache)


def test_the_journal_records_each_gateway_and_role_apart(tmp_path):
    from stonks.execution.brokers.ibkr.journal import JournalingIbClient

    config = CONFIG.model_copy(update={"journal": {"enabled": True, "dir": tmp_path}}, deep=True)
    config = type(CONFIG).model_validate(config.model_dump())
    broker = connect_ibkr(
        config, gateway="paper", role="sync", client_factory=lambda e: FakeIbGateway()
    )
    assert isinstance(broker.client, JournalingIbClient)
    broker.ensure_ready()
    files = list((tmp_path / "paper" / "sync").glob("*.jsonl"))
    assert len(files) == 1 and files[0].read_text(encoding="utf-8").strip()
    off = connect_ibkr(CONFIG, gateway="paper", client_factory=lambda e: FakeIbGateway())
    assert not isinstance(off.client, JournalingIbClient)


def test_order_ref_lookup(state):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, broker_ref,"
        " created_at, updated_at) VALUES ('long-id', 'AAPL.US', 'buy', 1, 'market', 'pending',"
        " 'stk-abc', 'x', 'x')"
    )
    lookup = order_ref_lookup(state)
    assert lookup("stk-abc") == "long-id"
    assert lookup("stk-zzz") is None


def test_close_runs_owned_closers():
    closed = []

    class Closable(FakeIbGateway):
        def close(self):
            closed.append("client")

    broker = connect_ibkr(CONFIG, gateway="paper", client_factory=lambda e: Closable())
    broker.on_close(lambda: closed.append("state"))
    broker.close()
    broker.close()  # its session went back the first time
    assert closed == ["client", "state"]


def test_a_cash_gateway_trades_long_only_and_a_margin_gateway_checks_borrow():
    from stonks.execution.borrow import FlatBorrow
    from stonks.execution.brokers.ibkr.borrow import IbkrBorrowSource

    cash = connect_ibkr(CONFIG, gateway="paper", client_factory=lambda ep: FakeIbGateway())
    assert (cash.account_type, cash.allow_short, cash.borrow) == ("cash", False, None)
    margin_cfg = IbkrBrokerConfig(
        gateways={"m": {"host": "h", "port": 1, "mode": "paper", "account_type": "margin"}}
    )
    fees = FlatBorrow()
    margin = connect_ibkr(margin_cfg, client_factory=lambda ep: FakeIbGateway(), borrow_fees=fees)
    assert (margin.account_type, margin.allow_short) == ("margin", True)
    assert isinstance(margin.borrow, IbkrBorrowSource)
    with pytest.raises(ValueError, match="account_type"):
        IbkrBrokerConfig(gateways={"m": {"host": "h", "port": 1, "mode": "paper",
                                         "account_type": "cfd"}})  # fmt: skip


def test_connect_ibkr_reads_the_portfolio_stage(state):
    from stonks.core.types import Order
    from stonks.execution.brokers.base import LiveTradingRefusedError
    from stonks.production.live.stages import change_stage

    fake = FakeIbGateway(["U1"])
    live = CONFIG.gateways["live"].model_copy(update={"portfolios": ["pf_default"]})
    config = CONFIG.model_copy(update={"gateways": {**CONFIG.gateways, "live": live}})
    broker = connect_ibkr(
        config, portfolio_id="pf_default", state=state, client_factory=lambda e: fake
    )
    order = Order(client_id="c1", ticker="AAPL.US", side="buy", quantity=1.0, decision_price=10.0)
    with pytest.raises(LiveTradingRefusedError, match="sim_paper"):
        broker.place_order(order)
    for stage in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(
            state, "pf_default", stage, actor="u", reason="r",
            gate_report={"target": stage, "passed": True},
        )  # fmt: skip
    broker.place_order(order)
    assert fake.sent_count("c1") == 1
    # a gateway picked by name that serves one portfolio reads that one
    named = connect_ibkr(config, gateway="live", state=state, client_factory=lambda e: fake)
    assert named._stage_lookup is not None and named._stage_lookup() == "live_small"


def test_order_ref_lookup_maps_a_hashed_ref_back_through_the_ledger(state):
    from stonks.execution.brokers.ibkr.orders import broker_ref

    def add(client_id: str) -> None:
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at) VALUES (?, 'AAPL.US', 'buy', 1, 'market', 'pending',"
            " 'x', 'x')",
            [client_id],
        )

    stock = "2026-09-28:pf_default:a-long-registered-strategy-id:AAPL.US:buy"
    combo = "cmb-" + "c" * 50
    add(stock)
    lookup = order_ref_lookup(state, 40)
    assert lookup(broker_ref(stock, 40)) == stock
    # a combo's BAG ref names the combo, whose legs are the ledger rows
    add(f"{combo}:0")
    add(f"{combo}:1")
    assert lookup(broker_ref(combo, 40)) == combo
    assert lookup("stk-unknownunknownunkn") is None


def _owned(owner: str | None) -> IbkrBrokerConfig:
    gw = {"host": "gw-2", "port": 4003, "mode": "paper", "portfolios": ["pf_default"]}
    if owner is not None:
        gw["owner"] = owner
    return IbkrBrokerConfig(gateways={"login2": gw})


def test_one_persons_gateway_never_serves_another_persons_portfolio(state):
    """REQ-EXEC-CONN-10 (owner decision EXEC3): one gateway per IBKR login,
    and a gateway that names its owner serves only that owner's portfolios."""
    from stonks.execution.brokers.base import LiveTradingRefusedError

    [row] = state.sql("SELECT owner_id FROM portfolios WHERE id = 'pf_default'")
    fake = FakeIbGateway()
    mine = connect_ibkr(
        _owned(row["owner_id"]), portfolio_id="pf_default", state=state,
        client_factory=lambda e: fake,
    )  # fmt: skip
    assert mine.portfolios == ("pf_default",)
    with pytest.raises(LiveTradingRefusedError, match="another person"):
        connect_ibkr(
            _owned("usr_someone_else"), portfolio_id="pf_default", state=state,
            client_factory=lambda e: fake,
        )  # fmt: skip
    # no owner named: the admin's shared gateway, as before
    connect_ibkr(_owned(None), portfolio_id="pf_default", state=state,
                 client_factory=lambda e: fake)  # fmt: skip


def test_a_paper_auction_fallback_lands_in_the_audit_log(state):
    """REQ-EXEC-BRK-19: the broker_paper gate report reads it."""
    from stonks.core.types import Order
    from stonks.production.live.gates import AUCTION_FALLBACK_ACTION

    fake = FakeIbGateway()
    broker = connect_ibkr(
        _owned(None), portfolio_id="pf_default", state=state, client_factory=lambda e: fake
    )
    for stage in ("gateway_readonly", "broker_paper"):
        from stonks.production.live.stages import change_stage

        change_stage(state, "pf_default", stage, actor="u", reason="r",
                     gate_report={"target": stage, "passed": True})  # fmt: skip
    fake.reject_next = (201, "Order rejected - reason: OPG orders are not supported")
    order = Order(client_id="c9", ticker="AAPL.US", side="buy", quantity=1.0, decision_price=10.0)
    broker.place_order(order)
    [row] = state.sql(
        "SELECT target_id, portfolio_id FROM audit_log WHERE action = ?", [AUCTION_FALLBACK_ACTION]
    )
    assert tuple(row) == ("c9", "pf_default")


def test_a_convert_profile_gives_the_broker_its_conversion_and_audits_it(state):
    """REQ-EXEC-SAFE-16: an EUR account with fx_policy convert converts
    before a USD buy, and each conversion is an audit_log row (never pruned,
    REQ-EXEC-ORD-11)."""
    from stonks.accounts.rules import AccountProfile
    from stonks.accounts.rules.profiles import set_profile
    from stonks.execution.brokers.ibkr.factory import FX_CONVERSION_ACTION, fx_funding_for
    from stonks.execution.fx_conversion import FxConversionSettings

    assert fx_funding_for(state, "pf_default", FxConversionSettings()) is None
    profile = AccountProfile(
        portfolio_id="pf_default", jurisdiction="eu", base_currency="EUR", fx_policy="convert"
    )
    set_profile(state, profile, actor="u")
    funding = fx_funding_for(state, "pf_default", FxConversionSettings())
    assert funding is not None and funding.base_currency == "EUR"
    assert funding.record is not None
    funding.record({"client_id": "c1", "pair": "EUR.USD", "status": "filled"})
    [row] = state.sql(
        "SELECT target_id, portfolio_id FROM audit_log WHERE action = ?", [FX_CONVERSION_ACTION]
    )
    assert tuple(row) == ("c1", "pf_default")
    fake = FakeIbGateway()
    broker = connect_ibkr(
        _owned(None), portfolio_id="pf_default", state=state, client_factory=lambda e: fake
    )
    assert broker.fx_funding is not None


# ---- a conversion IBKR has no quote for (REQ-EXEC-SAFE-16) ---------------------------------


@pytest.fixture
def rates(tmp_path):
    """A lake whose last EUR/USD rate is from ``day``."""

    def store(day: date) -> Path:
        path = tmp_path / "lake.duckdb"
        with DuckDBLake(path) as lake:
            lake.migrate()
            row = {
                "base_currency": "EUR", "quote_currency": "USD", "observation_date": day,
                "rate": 1.1, "source": "ecb",
            }  # fmt: skip
            lake.upsert_fx_rates(pd.DataFrame([row]))
        return path

    return store


def _converting_broker(state, lake_path):
    from stonks.accounts.rules import AccountProfile
    from stonks.accounts.rules.profiles import set_profile

    profile = AccountProfile(
        portfolio_id="pf_default", jurisdiction="eu", base_currency="EUR", fx_policy="convert"
    )
    set_profile(state, profile, actor="u")
    gw = eur_gateway()
    gw.snapshot_data.clear()  # a login without currency market data
    broker = connect_ibkr(
        _owned(None),
        portfolio_id="pf_default",
        state=state,
        client_factory=lambda e: gw,
        clock=FixedClock(NOW),
        lake_path=lake_path,
    )
    return broker, gw


NOW = datetime(2026, 9, 28, 19, 0, tzinfo=UTC)  # a Monday


def test_a_conversion_without_a_quote_uses_the_stored_rate(state, rates):
    broker, gw = _converting_broker(state, rates(date(2026, 9, 25)))
    broker.place_order(stock_buy("t1-AAPL"))
    assert [c.symbol for c, _ in gw.sent] == ["EUR", "AAPL"]


def test_the_stored_rate_reads_while_this_process_writes_the_lake(state, rates):
    path = rates(date(2026, 9, 28))
    broker, gw = _converting_broker(state, path)
    with DuckDBLake(path):  # as inside `stonks serve`
        broker.place_order(stock_buy("t1-AAPL"))
    assert len(gw.sent) == 2


def test_an_old_stored_rate_or_no_lake_refuses_the_buy(state, rates, tmp_path):
    for i, path in enumerate((rates(date(2026, 9, 21)), tmp_path / "none.duckdb", None)):
        broker, gw = _converting_broker(state, path)
        with pytest.raises(OrderRejectedError, match=r"no EUR.USD rate"):
            broker.place_order(stock_buy(f"t{i}-AAPL"))
        assert gw.sent == []
    assert not (tmp_path / "none.duckdb").exists()


def test_a_lake_another_process_holds_is_no_rate(monkeypatch, tmp_path):
    from stonks.fx.stored import stored_rate_lookup
    from stonks.store.lake import LakeLocked

    path = tmp_path / "lake.duckdb"
    path.touch()

    def held(*_a, **_k):
        raise LakeLocked(path)

    monkeypatch.setattr("stonks.store.lake.DuckDBLake", held)
    assert stored_rate_lookup(path, FixedClock(NOW))("EUR", "USD") is None


def test_every_broker_that_may_buy_gets_the_lake(tmp_path, monkeypatch):
    from stonks.config import Settings
    from stonks.core.types import Portfolio
    from stonks.engine.process import ibkr_intraday_broker
    from stonks.execution.brokers import make_broker
    from stonks.execution.brokers.ibkr import factory

    settings = Settings()
    settings.lake.path = tmp_path / "lake.duckdb"
    settings.state.path = tmp_path / "state.sqlite"
    paths: list = []

    def refuse(*_a, lake_path=None, **_k):
        paths.append(lake_path)
        raise BrokerError("stop here")

    monkeypatch.setattr(factory, "connect_ibkr", refuse)
    settings.brokers.ibkr = CONFIG.model_copy(
        update={"gateways": {"paper": CONFIG.gateways["paper"].model_copy(
            update={"portfolios": ["pf_default"]})}}
    )  # fmt: skip
    for build in (
        lambda: make_broker(settings, Portfolio(cash=0.0), kind="ibkr"),
        lambda: ibkr_intraday_broker(settings, "pf_default"),
    ):
        with pytest.raises(BrokerError, match="stop here"):
            build()
    assert paths == [settings.lake.path] * 2
