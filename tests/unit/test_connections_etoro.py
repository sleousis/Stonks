"""The ``etoro`` connection provider: accounts, cash, positions and
activities from a fake eToro, and the trader's gates (trading off by
default, real money only when allowed, keys that cannot write)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.connections.base import (
    Capability,
    CapabilityMissing,
    Credentials,
    ProviderAuthError,
    ProviderContext,
    ProviderError,
)
from stonks.connections.providers.etoro import EtoroConnection, env_of
from stonks.connections.ratelimit import reset_limiters
from stonks.connections.registry import provider_classes
from stonks.connections.settings import ConnectionsConfig
from stonks.core.types import Order
from stonks.execution.brokers.base import OrderRejectedError
from stonks.execution.brokers.etoro.instruments import reset_catalogs
from tests.fakes.etoro_server import API_KEY, USER_KEY, FakeEtoro, FakeInstrument


@pytest.fixture(autouse=True)
def _fresh():
    reset_catalogs()
    reset_limiters()
    yield
    reset_catalogs()
    reset_limiters()


def connect(fake: FakeEtoro, *, paper: str | None = None, **etoro) -> EtoroConnection:
    fields = {"api_key": API_KEY, "user_key": USER_KEY}
    if paper is not None:
        fields["paper"] = paper
    config = ConnectionsConfig(enabled_providers=("etoro",), etoro=etoro)
    context = ProviderContext(config=config, connection_id="con_1", transport=fake.transport(),
                              sleep=lambda s: None)  # fmt: skip
    return EtoroConnection.open(Credentials(fields), context)


def test_registered_with_keys_paper_and_trading_off_by_default():
    cls = provider_classes()["etoro"]
    assert cls is EtoroConnection
    assert cls.credential_fields == ("api_key", "user_key")
    assert cls.has_paper and not cls.needs_gateway and cls.auth_flow == "api_key"
    off = cls.capabilities_for(ConnectionsConfig())
    assert Capability.TRADE not in off and Capability.READ_POSITIONS in off
    on = cls.capabilities_for(ConnectionsConfig(etoro={"trading": True}))
    assert Capability.TRADE in on and Capability.SHORT not in on


def test_the_paper_flag_picks_the_environment():
    assert env_of(Credentials({})) == "demo"
    assert env_of(Credentials({"paper": "true"})) == "demo"
    assert env_of(Credentials({"paper": "false"})) == "real"


def test_accounts_name_the_environment_and_keep_no_personal_data():
    fake = FakeEtoro(env="demo")
    (acc,) = connect(fake).accounts()
    assert acc.id == "demo-4242"
    assert (acc.name, acc.currency, acc.institution, acc.number_mask) == (
        "eToro demo", "USD", "eToro", "…4242",
    )  # fmt: skip
    assert "Private" not in repr(acc) and "private-username" not in repr(acc)


def test_a_key_for_the_other_environment_is_refused_at_connect():
    fake = FakeEtoro(env="demo")  # the key is a demo key
    with pytest.raises(ProviderAuthError):
        connect(fake, paper="false").accounts()


def test_balances_follow_etoros_equity_formula():
    fake = FakeEtoro(credit=2_000.0)
    fake.add_position(1001, 10, 150.0)
    fake.positions[-1]["unrealizedPnL"]["pnL"] = 100.0
    conn = connect(fake)
    (acc,) = conn.accounts()
    bal = conn.balances(acc.id)
    assert (bal.currency, bal.cash, bal.buying_power) == ("USD", 2_000.0, 2_000.0)
    assert bal.total_value == pytest.approx(2_000.0 + 1_500.0 + 100.0)
    with pytest.raises(ProviderError):
        conn.balances("demo-1")


def test_positions_add_up_per_instrument_and_keep_uncovered_ones():
    fake = FakeEtoro()
    fake.add_position(1001, 3, 150.0)
    fake.add_position(1001, 2, 160.0)
    fake.add_position(1, 1000, 1.1, settlement=0)  # EURUSD: a CFD, not covered
    fake.add_position(1002, 4, 300.0, leverage=2)
    fake.mirrors.append({"mirrorID": 9, "positions": [dict(fake.positions[0], positionID=77,
                                                           mirrorID=9, units=1.0)]})  # fmt: skip
    conn = connect(fake)
    (acc,) = conn.accounts()
    by = {p.raw_symbol: p for p in conn.positions(acc.id)}
    assert by["AAPL"].ticker == "AAPL.US" and by["AAPL"].quantity == 6.0
    assert "copy trading" in (by["AAPL"].description or "")
    assert by["EURUSD"].ticker is None and "CFD" in (by["EURUSD"].description or "")
    assert by["MSFT"].ticker == "MSFT.US" and "leveraged" in (by["MSFT"].description or "")


def test_activities_are_opens_and_closes_for_tax_lots():
    fake = FakeEtoro()
    still_open = fake.add_position(1001, 3, 150.0, opened="2026-02-01T15:00:00Z")
    fake.history.append(
        {"positionId": 555, "instrumentId": 1002, "isBuy": True, "leverage": 1,
         "openRate": 300.0, "openTimestamp": "2026-01-10T15:00:00Z", "closeRate": 330.0,
         "closeTimestamp": "2026-02-20T15:00:00Z", "units": 2.0, "investment": 600.0,
         "netProfit": 60.0, "fees": 1.5}
    )  # fmt: skip
    conn = connect(fake)
    (acc,) = conn.accounts()
    acts = {a.provider_activity_id: a for a in conn.activities(acc.id, date(2026, 1, 1))}
    buy = acts[f"open:{still_open}"]
    assert (buy.ticker, buy.quantity, buy.price, buy.amount) == ("AAPL.US", 3.0, 150.0, -450.0)
    opened = acts["open:555"]
    assert (opened.ticker, opened.quantity, opened.trade_date) == (
        "MSFT.US",
        2.0,
        date(2026, 1, 10),
    )
    (close_id,) = [k for k in acts if k.startswith("close:555:")]
    close = acts[close_id]
    assert (close.quantity, close.price, close.amount, close.fee) == (-2.0, 330.0, 660.0, 1.5)
    assert all(a.kind == "trade" and a.currency == "USD" for a in acts.values())


def _closed(instrument_id: int, units: float, opened: float, closed: float, usd: float, **more):
    """A closed trade, ``usd`` for one unit of its rates all along."""
    spent = units * opened * usd / more.get("leverage", 1)
    return {"positionId": 555, "instrumentId": instrument_id, "isBuy": True, "leverage": 1,
            "openRate": opened, "openTimestamp": "2026-01-10T15:00:00Z", "closeRate": closed,
            "closeTimestamp": "2026-02-20T15:00:00Z", "units": units, "investment": spent,
            "netProfit": units * (closed - opened) * usd, "fees": 0.0} | more  # fmt: skip


def _closed_in_two_parts() -> FakeEtoro:
    """100 shares of MSFT bought in January, 60 sold in February and the
    last 40 in March."""
    fake = FakeEtoro()
    for units, closed in ((60.0, "2026-02-01T15:00:00Z"), (40.0, "2026-03-01T15:00:00Z")):
        fake.history.append(_closed(1002, units, 300.0, 330.0, 1.0, closeTimestamp=closed))
    return fake


def test_a_position_closed_in_parts_keeps_its_whole_buy():
    """The sync after the last close asks from a week before it, so the
    earlier closes are not in its answer."""
    conn = connect(_closed_in_two_parts())
    (acc,) = conn.accounts()
    acts = {a.provider_activity_id: a for a in conn.activities(acc.id, date(2026, 2, 22))}
    buy = acts["open:555"]
    assert (buy.quantity, buy.amount) == (100.0, -30_000.0)
    assert [a.quantity for a in acts.values() if a.quantity and a.quantity < 0] == [-40.0]


def test_a_history_that_cannot_be_read_fails_the_sync_not_the_buy():
    fake = _closed_in_two_parts()
    conn = connect(fake)
    (acc,) = conn.accounts()
    history, reads = conn._account.history, []

    def second_read_fails(since):
        reads.append(since)
        if len(reads) == 2:
            raise ProviderError("trade history failed")
        return history(since)

    conn._account.history = second_read_fails  # type: ignore[method-assign]
    with pytest.raises(ProviderError):
        conn.activities(acc.id, date(2026, 2, 22))
    assert reads[1] == date(2026, 1, 10)


def test_a_cut_off_history_leaves_the_stored_buy_alone(monkeypatch):
    monkeypatch.setattr("stonks.connections.providers.etoro.HISTORY_LIMIT", 2)
    conn = connect(_closed_in_two_parts())
    (acc,) = conn.accounts()
    (only,) = conn.activities(acc.id, date(2026, 2, 22))
    assert only.quantity == -40.0


def test_holdings_are_in_the_currency_of_the_instrument():
    fake = FakeEtoro()
    fake.add_position(1001, 2, 150.0)
    fake.add_position(1003, 1000, 201.0)  # BARC.L, in pence
    fake.positions[-1]["unrealizedPnL"]["pnL"] = 1000 * (200.0 - 201.0) * 0.0127
    fake.add_position(1007, 3, 150.0)  # SAP.DE
    conn = connect(fake)
    (acc,) = conn.accounts()
    by = {p.ticker: (p.currency, p.price, p.market_value) for p in conn.positions(acc.id)}
    assert by["AAPL.US"] == ("USD", 199.5, 300.0)
    assert by["BARC.LSE"] == ("GBP", pytest.approx(2.00), pytest.approx(2000.0))
    assert by["SAP.XETRA"] == ("EUR", 150.0, pytest.approx(450.0))
    # the account itself stays in dollars
    held = 300.0 + 1000 * 200.0 * 0.0127 + 450.0 * 1.16
    assert conn.balances(acc.id).total_value == pytest.approx(10_000.0 + held)


def test_trades_are_in_the_currency_of_the_instrument():
    fake = FakeEtoro()
    london = fake.add_position(1003, 1000, 201.0)
    xetra = fake.add_position(1007, 3, 150.0)
    fake.history.append(_closed(1003, 100, 190.0, 210.0, 0.0127, fees=1.27))
    conn = connect(fake)
    (acc,) = conn.accounts()
    acts = {
        a.provider_activity_id.split(":2026")[0]: a
        for a in conn.activities(acc.id, date(2026, 1, 1))
    }
    money = {k: (a.currency, a.price, a.amount, a.fee) for k, a in acts.items()}
    near = pytest.approx
    assert money[f"open:{london}"] == ("GBP", near(2.01), near(-2010.0), None)
    assert money[f"open:{xetra}"] == ("EUR", 150.0, near(-450.0), None)
    assert money["open:555"] == ("GBP", near(1.90), near(-190.0), None)
    assert money["close:555"] == ("GBP", near(2.10), near(210.0), near(1.0))


def test_a_leveraged_short_keeps_its_own_money():
    fake = FakeEtoro()
    profit = 10 * 30.0 * 1.16
    short = _closed(1007, 10, 150.0, 120.0, 1.16, isBuy=False, leverage=2, netProfit=profit)
    fake.history.append(short)
    conn = connect(fake)
    (acc,) = conn.accounts()
    opened, closed = conn.activities(acc.id, date(2026, 1, 1))
    assert (opened.currency, opened.quantity, opened.price) == ("EUR", -10.0, 150.0)
    assert opened.amount == pytest.approx(-750.0)  # the margin, half of 1500
    assert (closed.currency, closed.quantity, closed.price) == ("EUR", 10.0, 120.0)
    assert closed.amount == pytest.approx(750.0 + 300.0)


@pytest.mark.parametrize("conversion", [1.0, 1.27], ids=["dollars", "pounds"])
def test_a_price_in_no_known_currency_is_turned_into_dollars(conversion):
    fake = FakeEtoro()
    fake.instruments[1010] = FakeInstrument(
        1010, "VUSA.L", type="ETF", exchange_id=7, bid=80.0, ask=80.5, conversion=conversion
    )
    fake.add_position(1010, 10, 80.0)
    conn = connect(fake)
    (acc,) = conn.accounts()
    (held,) = conn.positions(acc.id)
    (bought,) = conn.activities(acc.id, date(2026, 1, 1))
    assert held.ticker == bought.ticker == "VUSA.LSE"
    assert (held.currency, bought.currency) == ("USD", "USD")
    assert held.price == bought.price == pytest.approx(80.0 * conversion)
    assert held.market_value == -bought.amount == pytest.approx(800.0 * conversion)


def test_a_price_nothing_can_place_is_left_out():
    fake = FakeEtoro()
    fake.add_position(1007, 3, 150.0)
    [row] = fake.positions
    for key in ("initialAmountInDollars", "openConversionRate"):
        del row[key]
    row["unrealizedPnL"] = {"pnL": 0.0, "closeRate": 150.0}
    conn = connect(fake)
    (acc,) = conn.accounts()
    (held,) = conn.positions(acc.id)
    (bought,) = conn.activities(acc.id, date(2026, 1, 1))
    assert (held.currency, held.price) == ("USD", None)
    assert held.market_value == pytest.approx(3 * 150.0 * 1.16)
    assert (bought.currency, bought.price, bought.amount) == ("USD", None, None)


def test_a_price_that_is_no_number_reads_as_missing():
    fake = FakeEtoro()
    fake.history.append(
        {"positionId": 555, "instrumentId": 1002, "isBuy": True, "leverage": 1,
         "openRate": "NaN", "openTimestamp": "2026-01-10T15:00:00Z", "closeRate": "Infinity",
         "closeTimestamp": "2026-02-20T15:00:00Z", "units": 2.0, "investment": 600.0,
         "netProfit": 60.0, "fees": 1.5}
    )  # fmt: skip
    conn = connect(fake)
    (acc,) = conn.accounts()
    opened, closed = conn.activities(acc.id, date(2026, 1, 1))
    assert (opened.quantity, opened.price) == (2.0, None)
    assert (closed.quantity, closed.price) == (-2.0, None)


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "n/a"])
def test_cash_that_is_no_number_fails_the_read(bad):
    fake = FakeEtoro(credit=bad)
    with pytest.raises(ProviderError, match="cash"):
        connect(fake).accounts()


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "n/a"])
def test_a_holding_whose_quantity_is_no_number_fails_the_read(bad):
    fake = FakeEtoro()
    fake.add_position(1001, 2, 150.0)
    conn = connect(fake)
    (acc,) = conn.accounts()
    fake.positions[0]["units"] = bad
    with pytest.raises(ProviderError, match="1001"):
        conn.positions(acc.id)


def test_the_trader_is_refused_while_trading_is_off():
    conn = connect(FakeEtoro())
    (acc,) = conn.accounts()
    with pytest.raises(CapabilityMissing, match="trading = true"):
        conn.trader(acc.id)


def test_a_key_without_write_scope_cannot_trade():
    fake = FakeEtoro(scopes=["etoro-public:demo:read"])
    conn = connect(fake, trading=True)
    (acc,) = conn.accounts()
    with pytest.raises(ProviderError, match="Write permission"):
        conn.trader(acc.id)
    fake.scopes = ["etoro-public:demo:write"]
    assert connect(fake, trading=True).trader(acc.id).real_money is False


def test_real_money_opens_need_allow_real_money_but_closes_go_out():
    fake = FakeEtoro(env="real")
    fake.add_position(1001, 2, 150.0)
    conn = connect(fake, paper="false", trading=True)
    (acc,) = conn.accounts()
    trader = conn.trader(acc.id)
    assert trader.real_money is True
    with pytest.raises(OrderRejectedError, match="allow_real_money"):
        trader.place_order(Order(client_id="b1", ticker="AAPL.US", side="buy", quantity=1))
    trader.place_order(Order(client_id="s1", ticker="AAPL.US", side="sell", quantity=2))
    assert len(fake.close_orders) == 1 and not fake.orders

    allowed = connect(fake, paper="false", trading=True, allow_real_money=True)
    allowed.accounts()
    allowed.trader(acc.id).place_order(
        Order(client_id="b2", ticker="AAPL.US", side="buy", quantity=1)
    )
    assert len(fake.orders) == 1


def test_errors_never_carry_the_keys():
    fake = FakeEtoro()
    fake.queue("/api/v1/me", 400, body={"errorMessage": f"bad {API_KEY} {USER_KEY}"})
    with pytest.raises(ProviderError) as info:
        connect(fake).accounts()
    assert API_KEY not in str(info.value) and USER_KEY not in str(info.value)
    assert "api_key" not in repr(Credentials({"api_key": API_KEY})) or API_KEY not in repr(
        Credentials({"api_key": API_KEY})
    )


def test_close_releases_the_client_unless_a_trader_holds_it():
    fake = FakeEtoro()
    conn = connect(fake)
    (acc,) = conn.accounts()
    conn.close()
    with pytest.raises(RuntimeError):
        conn.balances(acc.id)  # the HTTP client is closed

    trading = connect(fake, trading=True)
    trader = trading.trader(acc.id)
    trading.close()
    assert trader.fetch_portfolio().cash == pytest.approx(10_000.0)
    trader.close()
