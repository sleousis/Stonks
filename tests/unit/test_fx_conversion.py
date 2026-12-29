"""Currency conversion before a buy (REQ-EXEC-SAFE-16): the ticket shows the
conversion and its cost, and the IBKR broker converts just before the buy."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.accounts.rules import (
    AccountProfile,
    AccountRuleInputs,
    InstrumentFacts,
    run_account_rules,
)
from stonks.core.types import Order
from stonks.execution.brokers.base import LiveAccountState, OrderRejectedError
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.brokers.ibkr.client import (
    IbAccountValue,
    IbContract,
    IbContractDetails,
    IbPosition,
    IbSnapshot,
)
from stonks.execution.fx_conversion import (
    FxConversionSettings,
    FxFunding,
    conversion_note,
    max_foreign_for,
    pair_for,
    plan_conversion,
)
from stonks.fx.book import BookFx
from stonks.production.rules._account_settings import AccountRulesSettings
from tests.fakes.ib_gateway import AAPL, MSFT, T0, FakeIbGateway

FX = FxConversionSettings()
AS_OF = date(2026, 9, 28)
ACCOUNT = "DU1234567"

# ---- pure helpers -----------------------------------------------------------------------


def test_pairs_follow_the_market_convention():
    assert pair_for("USD", "EUR") == ("EUR", "USD")
    assert pair_for("EUR", "GBP") == ("EUR", "GBP")
    assert pair_for("JPY", "USD") == ("USD", "JPY")
    assert pair_for("SEK", "NOK") == ("NOK", "SEK")
    with pytest.raises(ValueError):
        pair_for("EUR", "eur")


def test_a_plan_adds_the_buffer_and_the_cost():
    plan = plan_conversion(1_000.0, base="EUR", foreign="USD", rate=0.9, settings=FX)
    assert plan.foreign_amount == pytest.approx(1_010.0)
    assert plan.base_amount == pytest.approx(909.0)
    # commission: 0.2 bps of 909 is below the 2.00 minimum; spread 1 bp
    assert plan.cost == pytest.approx(2.0 + 0.0909)
    assert plan.total == pytest.approx(909.0 + 2.0909)
    note = conversion_note(plan)
    assert "909.00 EUR" in note and "1,010.00 USD" in note and "2.09 EUR" in note


def test_the_largest_conversion_fits_the_cash_with_its_cost():
    most = max_foreign_for(500.0, rate=0.9, settings=FX)
    plan = plan_conversion(most, base="EUR", foreign="USD", rate=0.9, settings=FX)
    assert plan.total == pytest.approx(500.0)
    assert max_foreign_for(1.5, rate=0.9, settings=FX) == 0.0


# ---- the ticket: account rule fx_funding with fx_policy convert -------------------------


SETTINGS = AccountRulesSettings(enabled=True)
FACTS = {
    "AAPL.US": InstrumentFacts(security_type="common_stock", currency="USD"),
    "MSFT.US": InstrumentFacts(security_type="common_stock", currency="USD"),
}
#: Euros, for a price of 100 dollars each at 0.9.
PRICES = {"AAPL.US": 90.0, "MSFT.US": 90.0}
BOOK_FX = BookFx("EUR", AS_OF, {"AAPL.US": 0.9, "MSFT.US": 0.9})


def eur_account(eur: float = 10_000.0, usd: float = 0.0) -> LiveAccountState:
    by_ccy = {"EUR": eur} | ({"USD": usd} if usd else {})
    return LiveAccountState(
        equity=10_000.0,
        cash=10_000.0,
        settled_cash=10_000.0,
        available_funds=10_000.0,
        buying_power=10_000.0,
        currency="EUR",
        account_type="cash",
        cash_by_currency=by_ccy,
        reported_type="cash",
    )


def eur_inputs(account: LiveAccountState) -> AccountRuleInputs:
    profile = AccountProfile(
        portfolio_id="pf_live", jurisdiction="eu", base_currency="EUR", fx_policy="convert"
    )
    return AccountRuleInputs(profile=profile, as_of=AS_OF, account=account, instruments=FACTS)


def run(orders: list[Order], account: LiveAccountState, fx: BookFx = BOOK_FX):
    return run_account_rules(orders, eur_inputs(account), SETTINGS, PRICES, {}, fx=fx)


def buy(ticker: str, qty: float, i: int = 0) -> Order:
    return Order(client_id=f"b{i}", ticker=ticker, side="buy", quantity=qty)


def fx_verdicts(verdicts):
    return [v for v in verdicts if v.rule == "fx_funding"]


def test_convert_shows_the_conversion_and_its_cost_on_the_order():
    kept, verdicts = run([buy("AAPL.US", 10.0)], eur_account())
    assert [o.quantity for o in kept] == [10.0]
    (v,) = fx_verdicts(verdicts)
    assert v.action == "note" and v.quantity == 10.0
    assert "converts about 909.00 EUR to 1,010.00 USD" in v.reason
    assert "estimated cost 2.09 EUR" in v.reason


def test_dollars_held_are_spent_before_converting():
    kept, verdicts = run([buy("AAPL.US", 10.0)], eur_account(usd=400.0))
    (v,) = fx_verdicts(verdicts)
    assert "to 606.00 USD" in v.reason
    none, verdicts = run([buy("AAPL.US", 3.0)], eur_account(usd=400.0))
    assert fx_verdicts(verdicts) == [] and none[0].quantity == 3.0


def test_each_buy_converts_from_what_the_ones_before_left():
    orders = [buy("AAPL.US", 5.0, 1), buy("MSFT.US", 5.0, 2), buy("AAPL.US", 5.0, 3)]
    kept, verdicts = run(orders, eur_account(eur=1_000.0))
    assert [o.quantity for o in kept[:2]] == [5.0, 5.0]
    first = plan_conversion(500.0, base="EUR", foreign="USD", rate=0.9, settings=FX)
    # the first buffer (5 USD) is spent first by the second buy
    second = plan_conversion(495.0, base="EUR", foreign="USD", rate=0.9, settings=FX)
    left = 1_000.0 - first.total - second.total
    usd_left = second.foreign_amount - 495.0
    most = (usd_left + max_foreign_for(left, rate=0.9, settings=FX)) / 100.0
    assert kept[2].quantity == pytest.approx(most)
    assert fx_verdicts(verdicts)[-1].action == "clip"


def test_no_rate_or_an_old_one_opens_nothing_and_names_the_pair():
    """The dollars held cannot be spent either: without a rate the buy has no
    cost in the account's settled cash."""
    pair = "USD to EUR"
    for fx in (
        BookFx("EUR", AS_OF, missing={"AAPL.US": "USD"}),
        BookFx("EUR", AS_OF, {"AAPL.US": 0.9}, stale={"AAPL.US": f"the {pair} rate is old"}),
    ):
        kept, verdicts = run([buy("AAPL.US", 1.0)], eur_account(usd=300.0), fx)
        assert kept == []
        assert [v.rule for v in verdicts] == ["settled_cash"] and pair in verdicts[0].reason


# ---- the broker: IBKR converts right before the buy -------------------------------------

EURUSD = IbContractDetails(
    contract=IbContract(
        con_id=12087792,
        symbol="EUR",
        sec_type="CASH",
        currency="USD",
        exchange="IDEALPRO",
        local_symbol="EUR.USD",
    ),
    min_tick=0.00005,
)


def eur_gateway(*, usd: float = 0.0, fill_price: float | None = 1.1) -> FakeIbGateway:
    gw = FakeIbGateway(contracts=(AAPL, MSFT, EURUSD))
    rows = [
        IbAccountValue(ACCOUNT, "NetLiquidation", "10000", "EUR"),
        IbAccountValue(ACCOUNT, "TotalCashValue", "10000", "EUR"),
        IbAccountValue(ACCOUNT, "CashBalance", "10000", "EUR"),
    ]
    if usd:
        rows.append(IbAccountValue(ACCOUNT, "CashBalance", str(usd), "USD"))
    gw.values_by_account[ACCOUNT] = rows
    gw.snapshot_data[EURUSD.contract.con_id] = IbSnapshot(
        con_id=EURUSD.contract.con_id, last=None, bid=1.0999, ask=1.1001, time=T0
    )
    gw.cash_fill_price = fill_price
    return gw


def eur_broker(gw: FakeIbGateway, records: list, **fx) -> IbkrBroker:
    funding = FxFunding(
        base_currency="EUR", settings=FxConversionSettings(**fx), record=records.append
    )
    return IbkrBroker(gw, mode="paper", fx_funding=funding, sleep=lambda _s: None)


def stock_buy(client_id: str, ticker: str = "AAPL.US", qty: float = 10.0, price: float = 200.0):
    return Order(client_id=client_id, ticker=ticker, side="buy", quantity=qty, decision_price=price)


def test_a_usd_buy_converts_euros_first_then_goes_out():
    gw = eur_gateway()
    records: list = []
    broker = eur_broker(gw, records)
    broker.place_order(stock_buy("t1-AAPL"))
    (fx_contract, fx_order), (stock_contract, _) = gw.sent
    assert fx_contract.sec_type == "CASH" and fx_contract.exchange == "IDEALPRO"
    # 2,000 USD plus 1% at 1.1 USD per EUR: sell 1,837 EUR
    assert (fx_order.action, fx_order.order_type, fx_order.total_quantity) == ("SELL", "MKT", 1837)
    assert stock_contract.symbol == "AAPL"
    (rec,) = records
    assert rec["client_id"] == "t1-AAPL" and rec["status"] == "filled"
    assert rec["sell_currency"] == "EUR" and rec["buy_currency"] == "USD"
    assert rec["foreign_amount"] == pytest.approx(2_020.0)


def test_dollars_held_and_converted_carry_over_to_the_next_buy():
    gw = eur_gateway(usd=500.0)
    records: list = []
    broker = eur_broker(gw, records)
    broker.place_order(stock_buy("t1-AAPL", qty=2.0))  # 400 of the 500 held
    broker.place_order(stock_buy("t1-MSFT", ticker="MSFT.US", qty=3.0))  # 600: 100 left
    cash_orders = [r for c, r in gw.sent if c.sec_type == "CASH"]
    assert len(cash_orders) == 1
    # short 500 USD, plus 1%: 505 USD at 1.1 -> 460 EUR (rounded up)
    assert cash_orders[0].total_quantity == 460
    assert len(records) == 1


def test_a_conversion_that_does_not_fill_stops_the_buy():
    gw = eur_gateway(fill_price=None)
    records: list = []
    broker = eur_broker(gw, records, fill_wait_seconds=0.0)
    with pytest.raises(OrderRejectedError, match="conversion"):
        broker.place_order(stock_buy("t1-AAPL"))
    assert [c.sec_type for c, _ in gw.sent] == ["CASH"]
    assert gw.cancels  # the unfilled conversion is cancelled
    assert records[0]["status"] == "unfilled"


def test_a_buy_without_a_price_is_not_converted_blind():
    gw = eur_gateway()
    broker = eur_broker(gw, [])
    order = Order(client_id="t1-AAPL", ticker="AAPL.US", side="buy", quantity=1.0)
    with pytest.raises(OrderRejectedError, match="price"):
        broker.place_order(order)
    assert gw.sent == []


def test_a_resent_buy_never_converts_twice():
    gw = eur_gateway()
    records: list = []
    eur_broker(gw, records).place_order(stock_buy("t1-AAPL"))
    # a new process sends the same ticket again
    eur_broker(gw, records).place_order(stock_buy("t1-AAPL"))
    assert sum(1 for c, _ in gw.sent if c.sec_type == "CASH") == 1


def test_without_convert_no_conversion_is_made():
    gw = eur_gateway()
    broker = IbkrBroker(gw, mode="paper")
    broker.place_order(stock_buy("t1-AAPL"))
    assert [c.sec_type for c, _ in gw.sent] == ["STK"]


def test_conversions_stay_out_of_the_stock_ledger():
    gw = eur_gateway()
    broker = eur_broker(gw, [])
    broker.place_order(stock_buy("t1-AAPL"))
    gw.positions_by_account[ACCOUNT] = [IbPosition(ACCOUNT, EURUSD.contract, -1837.0)]
    assert broker.fetch_portfolio().positions == {}
    assert all(e.ticker != "EUR" for e in broker.executions(T0.replace(year=2000)))
    assert all(o.ticker != "EUR" for o in broker.open_orders())


GBPUSD = IbContractDetails(
    contract=IbContract(
        con_id=12087797, symbol="GBP", sec_type="CASH", currency="USD", exchange="IDEALPRO"
    ),
    min_tick=0.00005,
)


def test_a_usd_account_buys_pounds_on_the_pair_the_market_quotes():
    from tests.fakes.ib_gateway import VOD

    gw = FakeIbGateway(contracts=(VOD, GBPUSD))
    gw.values_by_account[ACCOUNT] = [
        IbAccountValue(ACCOUNT, "NetLiquidation", "10000", "USD"),
        IbAccountValue(ACCOUNT, "CashBalance", "10000", "USD"),
    ]
    gw.cash_fill_price = 1.25
    records: list = []
    funding = FxFunding(
        base_currency="USD",
        settings=FxConversionSettings(),
        fallback_rate=lambda first, second: 1.25 if (first, second) == ("GBP", "USD") else None,
        record=records.append,
    )
    broker = IbkrBroker(gw, mode="paper", fx_funding=funding, sleep=lambda _s: None)
    broker.place_order(stock_buy("t1-VOD", ticker="VOD.LSE", qty=100.0, price=0.7))
    (fx_contract, fx_order), _ = gw.sent
    # 70 GBP plus 1%: buy 71 GBP (rounded up), at the lake's rate (no IBKR quote)
    assert (fx_contract.symbol, fx_order.action, fx_order.total_quantity) == ("GBP", "BUY", 71)
    assert records[0]["rate"] == pytest.approx(1.25)


def test_no_quote_and_no_fallback_refuses_the_buy():
    gw = eur_gateway()
    gw.snapshot_data.clear()
    with pytest.raises(OrderRejectedError, match=r"no EUR.USD rate"):
        eur_broker(gw, []).place_order(stock_buy("t1-AAPL"))
    assert gw.sent == []


def test_a_pair_ibkr_does_not_list_refuses_the_buy():
    gw = eur_gateway()
    gw.contracts = [AAPL, MSFT]
    with pytest.raises(OrderRejectedError, match=r"no EUR.USD pair"):
        eur_broker(gw, []).place_order(stock_buy("t1-AAPL"))


def test_a_refused_conversion_refuses_the_buy_and_is_recorded():
    gw = eur_gateway()
    gw.reject_next = (201, "Order rejected - reason: no trading permissions for forex")
    records: list = []
    with pytest.raises(OrderRejectedError, match="not placed"):
        eur_broker(gw, records).place_order(stock_buy("t1-AAPL"))
    assert records[0]["status"] == "refused"
    assert [c.sec_type for c, _ in gw.sent] == ["CASH"]


def _earlier_conversion(gw: FakeIbGateway, client_id: str) -> None:
    """A conversion an earlier process sent for ``client_id``."""
    from stonks.execution.brokers.ibkr.client import IbOrderRequest

    ref = IbkrBroker(gw, mode="paper").broker_ref(client_id + "/fx")
    gw.connect()
    gw.place_order(
        EURUSD.contract,
        IbOrderRequest("SELL", 1837, "MKT", "DAY", order_ref=ref, account=ACCOUNT),
    )


def test_a_conversion_filled_earlier_is_not_made_again():
    gw = eur_gateway()
    _earlier_conversion(gw, "t1-AAPL")
    eur_broker(gw, []).place_order(stock_buy("t1-AAPL"))
    assert [c.sec_type for c, _ in gw.sent] == ["CASH", "STK"]


def test_a_conversion_left_unfilled_earlier_refuses_the_buy():
    gw = eur_gateway(fill_price=None)
    _earlier_conversion(gw, "t1-AAPL")
    with pytest.raises(OrderRejectedError, match="did not fill earlier"):
        eur_broker(gw, []).place_order(stock_buy("t1-AAPL"))


def test_the_broker_waits_for_a_slow_conversion_to_fill():
    gw = eur_gateway(fill_price=None)
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        trade = next(t for c, t in gw.sent if c.sec_type == "CASH")
        if len(waits) == 2:
            gw.fill(trade.order_ref, trade.total_quantity, 1.1, commission=1.75, currency="EUR")

    funding = FxFunding(base_currency="EUR", record=None)
    broker = IbkrBroker(gw, mode="paper", fx_funding=funding, sleep=sleep)
    broker.place_order(stock_buy("t1-AAPL"))
    assert len(waits) == 2
    assert [c.sec_type for c, _ in gw.sent] == ["CASH", "STK"]


def test_a_failing_record_never_changes_the_order():
    gw = eur_gateway()

    def broken(_facts) -> None:
        raise RuntimeError("audit log down")

    funding = FxFunding(base_currency="EUR", record=broken)
    IbkrBroker(gw, mode="paper", fx_funding=funding, sleep=lambda _s: None).place_order(
        stock_buy("t1-AAPL")
    )
    assert [c.sec_type for c, _ in gw.sent] == ["CASH", "STK"]


def test_a_plan_rejects_a_bad_rate_and_a_pair_needs_two_currencies():
    with pytest.raises(ValueError):
        plan_conversion(10.0, base="EUR", foreign="USD", rate=0.0, settings=FX)
    assert max_foreign_for(100.0, rate=float("nan"), settings=FX) == 0.0
    assert plan_conversion(0.0, base="EUR", foreign="USD", rate=0.9, settings=FX).cost == 0.0


def test_no_base_cash_for_the_conversion_drops_the_buy():
    kept, verdicts = run([buy("AAPL.US", 10.0)], eur_account(eur=1.0))
    assert kept == []
    (v,) = fx_verdicts(verdicts)
    assert v.action == "drop" and "cannot pay a conversion" in v.reason
