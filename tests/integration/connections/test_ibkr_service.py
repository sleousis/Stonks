"""The ``ibkr`` provider through ``ConnectionService`` (roadmap 19.3):
connect by gateway name, sync positions, cash and activities into the
state DB, and trade through ``open_trader``. The account is shared with
the owner's manual trading, so the book owns only what it opened."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from stonks.connections.outside_trades import outside_trades
from stonks.connections.providers import ibkr as provider
from stonks.connections.service import ConnectionService
from stonks.connections.settings import ConnectionsConfig
from stonks.core.types import Order
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.brokers.ibkr.client import IbContract, IbExecution
from stonks.execution.brokers.ibkr.contracts import SqliteContractCache
from stonks.execution.brokers.ibkr.flex import FlexClient
from stonks.execution.brokers.ibkr.settings import IbkrFlexSettings
from stonks.execution.reconcile import reconcile_orders
from stonks.production.ownership import managed_view, owned_positions
from tests.fakes.ib_gateway import AAPL, MSFT, FakeIbGateway, option, stock

ACCOUNT = "DU1234567"
TOYOTA = stock(4321, "7203", currency="JPY", primary="TSEJ")


@pytest.fixture(autouse=True)
def _fresh_sessions():
    provider.reset_sessions()
    provider.clear_flex_cache()
    yield
    provider.reset_sessions()
    provider.clear_flex_cache()


@pytest.fixture
def gw() -> FakeIbGateway:
    g = FakeIbGateway([ACCOUNT])
    g.set_values(NetLiquidation="100000", TotalCashValue="40000", BuyingPower="40000")
    g.set_position(MSFT, 7)  # the owner's own holding, bought by hand
    g.set_position(TOYOTA, 100)  # a market Stonks does not cover
    return g


@pytest.fixture
def ibkr_service(state, box, clock, gw) -> ConnectionService:
    config = ConnectionsConfig(
        enabled_providers=("ibkr",),
        ibkr={"gateways": {"paper": {"host": "gw", "port": 4004, "mode": "paper",
                                     "account_id": ACCOUNT}}},
    )  # fmt: skip
    return ConnectionService(state, config, box=box, clock=clock,
                             transports={"ibkr": lambda endpoint: gw})  # fmt: skip


def test_ibkr_is_offered_only_with_a_gateway(state, box, alice):
    bare = ConnectionService(state, ConnectionsConfig(enabled_providers=("ibkr",)), box=box)
    assert [p.name for p in bare.available_providers(alice)] == []
    info = {p.name: p for p in bare.providers(alice)}["ibkr"]
    assert info.can_trade and info.has_paper and info.credential_fields == ("gateway",)


def test_connect_sync_and_trade_with_ownership_by_attribution(ibkr_service, alice, state, gw):
    record = ibkr_service.connect_with_keys(alice, "ibkr", {"gateway": "paper"}, label="IBKR")
    (acc,) = ibkr_service.accounts(alice, record.id)
    assert (acc.external_account_id, acc.number_mask) == (ACCOUNT, "…4567")
    pid = acc.portfolio_id
    assert pid is not None

    result = ibkr_service.sync(alice, record.id)
    assert result.status == "ok"
    (pf,) = result.portfolios
    assert pf.unmapped == ("7203",)
    snap = state.sql(
        "SELECT cash, total_value, positions_json FROM portfolio_snapshots WHERE id = ?",
        [pf.snapshot_id],
    )[0]
    assert (snap["cash"], snap["total_value"]) == (40000.0, 100000.0)
    assert json.loads(snap["positions_json"]) == {"MSFT.US": 7.0}

    # the book trades through the connection
    trader = ibkr_service.open_trader(alice, pid)
    assert isinstance(trader, IbkrBroker)
    assert isinstance(trader.resolver.cache, SqliteContractCache)
    order = Order(client_id="t1-s1-AAPL.US-buy", ticker="AAPL.US", side="buy", quantity=10,
                  decision_price=200.0)  # fmt: skip
    state.execute(
        "INSERT INTO orders (client_id, tick_id, strategy_id, ticker, side, quantity,"
        " order_type, status, state, portfolio_id, created_at, updated_at)"
        " VALUES (?, NULL, NULL, 'AAPL.US', 'buy', 10, 'market', 'pending', 'pending', ?,"
        " 'x', 'x')",
        [order.client_id, pid],
    )
    trader.place_order(order)
    gw.fill(order.client_id, 10, 200.0, commission=1.0)
    gw.set_position(AAPL, 10)
    reconcile_orders(trader, state, now=gw.now, portfolio_id=pid)

    # the book owns AAPL only: the owner's MSFT stays external, never traded
    managed, external = managed_view(
        trader.fetch_portfolio(), owned_positions(state, pid, None, on=gw.now.date())
    )
    assert managed.positions == {"AAPL.US": 10.0}
    assert external == {"MSFT.US": 7.0, "7203": 100.0}

    # the next sync books the execution as an activity of the account
    again = ibkr_service.sync(alice, record.id)
    assert again.portfolios[0].activities_new == 1
    row = state.sql(
        "SELECT kind, ticker, quantity, fee FROM broker_activities WHERE portfolio_id = ?", [pid]
    )[0]
    assert (row["kind"], row["ticker"], row["quantity"], row["fee"]) == (
        "trade", "AAPL.US", 10.0, 1.0,
    )  # fmt: skip


CALL = option(77, "AAPL", date(2026, 12, 18), "C", 200.0)
CALL_ID = "AAPL.US:2026-12-18:C:200"
EURUSD = IbContract(12087792, "EUR", "CASH", "USD", "IDEALPRO", local_symbol="EUR.USD")
SEND = ("<FlexStatementResponse><Status>Success</Status><ReferenceCode>R</ReferenceCode>"
        "</FlexStatementResponse>")  # fmt: skip


def _statement(option_fields: str) -> str:
    row = f'<Trade accountId="{ACCOUNT}" currency="USD" tradeDate="20260303" levelOfDetail="EXECUTION"'
    return f"""<FlexQueryResponse><FlexStatements count="1">
<FlexStatement accountId="{ACCOUNT}" fromDate="20260303" toDate="20260303"><Trades>
{row} assetCategory="CASH" symbol="EUR.USD" tradeID="1" ibExecID="0001.01" quantity="5000"
  tradePrice="1.1" proceeds="-5500"/>
{row} assetCategory="OPT" symbol="AAPL  261218C00200000" tradeID="2" ibExecID="0002.01"
  quantity="2" tradePrice="5" proceeds="-1000" ibCommission="-1.3" {option_fields}/>
</Trades></FlexStatement></FlexStatements></FlexQueryResponse>"""


@pytest.mark.parametrize(
    "option_fields",
    ['underlyingSymbol="AAPL" strike="200" expiry="20261218" putCall="C" multiplier="100"', ""],
    ids=["named", "fields-left-out"],
)
def test_an_option_stonks_traded_counts_once_when_the_statement_arrives(
    ibkr_service, alice, state, gw, clock, monkeypatch, option_fields
):
    """Day 1 the session reports the trade, day 2 the statement does, under
    the same id. The book holds Stonks' own fill of it on both days."""
    record = ibkr_service.connect_with_keys(alice, "ibkr", {"gateway": "paper"})
    pid = ibkr_service.accounts(alice, record.id)[0].portfolio_id
    at = clock.now.isoformat()
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, order_type, quantity, status, created_at,"
        " updated_at, portfolio_id) VALUES ('o1', ?, 'buy', 'limit', 2, 'filled', ?, ?, ?)",
        [CALL_ID, at, at, pid],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at, portfolio_id)"
        " VALUES ('o1', ?, 2, 5.0, 1.3, ?, ?)",
        [CALL_ID, at, pid],
    )

    def execution(exec_id, contract, shares, price, **fields):
        return IbExecution(
            exec_id=exec_id, order_ref="", perm_id=1, contract=contract, side="BOT",
            shares=shares, price=price, time=clock.now, account=ACCOUNT, **fields,
        )  # fmt: skip

    def stored():
        return [
            (r["provider_activity_id"], r["ticker"], r["quantity"], r["price"], r["amount"])
            for r in state.sql("SELECT * FROM broker_activities WHERE portfolio_id = ?", [pid])
        ]

    bought = [("exec:0002.01", CALL_ID, 2.0, 5.0, pytest.approx(-1001.3))]
    gw._executions += [
        execution("0001.01", EURUSD, 5000, 1.10),
        execution("0002.01", CALL.contract, 2, 5.0, commission=1.3),
    ]
    assert ibkr_service.sync(alice, record.id).status == "ok"
    assert stored() == bought
    assert outside_trades(state, pid) == []

    gw._executions.clear()
    clock.now += timedelta(days=1)
    answers = [SEND, _statement(option_fields)]
    flex = FlexClient("tok-123456789", IbkrFlexSettings(query_id="1"),
                      transport=lambda url, params: answers.pop(0), sleep=lambda s: None)  # fmt: skip
    monkeypatch.setattr(provider.FlexClient, "from_env", classmethod(lambda cls, *a, **k: flex))
    assert ibkr_service.sync(alice, record.id).status == "ok"
    assert stored() == bought
    assert outside_trades(state, pid) == []


def test_a_wrong_account_is_an_auth_error_that_pauses_the_connection(
    ibkr_service, alice, state, gw
):
    record = ibkr_service.connect_with_keys(alice, "ibkr", {"gateway": "paper"})
    provider.reset_sessions()
    gw.accounts = ["DU7654321"]
    result = ibkr_service.sync(alice, record.id)
    assert result.status == "error"
    assert ibkr_service.get(alice, record.id).status == "error"
