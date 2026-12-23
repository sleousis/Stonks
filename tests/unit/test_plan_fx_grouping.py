"""A plan date converts at most once per currency for all its buys, and the
plan shows the smallest conversion fee first (REQ-LEAD-COST-3)."""

from __future__ import annotations

import pytest

from stonks.core.types import Order
from stonks.execution.brokers.base import BatchFunder, OrderRejectedError, broker_capabilities
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.fx_conversion import FxConversionSettings, FxFunding, needs_by_currency
from stonks.portfolio.contributions import ContributionLine, ContributionPlan
from stonks.production.plan_checks import estimate_plan_cost
from tests.unit.test_fx_conversion import eur_gateway


def _buy(client_id: str, ticker: str, qty: float, price: float | None) -> Order:
    return Order(client_id=client_id, ticker=ticker, side="buy", quantity=qty, decision_price=price)


def _broker(gw, records: list) -> IbkrBroker:
    funding = FxFunding(base_currency="EUR", settings=FxConversionSettings(), record=records.append)
    return IbkrBroker(gw, mode="paper", fx_funding=funding, sleep=lambda _s: None)


def _cash_orders(gw) -> list:
    return [r for c, r in gw.sent if c.sec_type == "CASH"]


# ---- pure: what each currency needs ------------------------------------------------------


def test_needs_add_up_per_currency_and_skip_the_base():
    needs = needs_by_currency(
        [("USD", 400.0), ("EUR", 100.0), ("usd", 600.0), ("GBP", 50.0)], base="EUR"
    )
    assert needs == {"GBP": 50.0, "USD": 1000.0}


def test_needs_ignore_nothing_to_buy():
    assert needs_by_currency([("USD", 0.0), ("USD", -5.0)], base="EUR") == {}


# ---- the plan shows the smallest conversion fee first ------------------------------------


def _plan(*lines: tuple[str, float, float]) -> ContributionPlan:
    return ContributionPlan(
        budget=200.0,
        lines=tuple(
            ContributionLine(ticker=t, quantity=1.0, price=amount, fill_price=amount, fee=fee)
            for t, amount, fee in lines
        ),
    )


def test_the_estimate_names_one_conversion_per_currency_and_its_minimum_fee():
    plan = _plan(("AAPL.US", 80.0, 1.0), ("MSFT.US", 80.0, 1.0), ("VWCE.XETRA", 30.0, 1.25))
    estimate = estimate_plan_cost(
        plan,
        plan_currency="EUR",
        currencies={"AAPL.US": "USD", "MSFT.US": "USD"},
        rate=lambda _c: 0.9,
    )
    assert estimate.conversions == 1
    # IBKR charges at least 2 EUR per conversion, whatever the amount.
    assert estimate.minimum_conversion_fee == pytest.approx(2.0)
    assert estimate.conversion >= estimate.minimum_conversion_fee


def test_no_foreign_buy_means_no_conversion_fee():
    estimate = estimate_plan_cost(
        _plan(("VWCE.XETRA", 190.0, 1.25)), plan_currency="EUR", currencies={}
    )
    assert estimate.conversions == 0
    assert estimate.minimum_conversion_fee == 0.0


# ---- IBKR: one conversion for the whole date ---------------------------------------------


def test_the_ibkr_broker_offers_funding_a_batch():
    broker = _broker(eur_gateway(), [])
    assert isinstance(broker, BatchFunder)
    assert "prefund" in broker_capabilities(broker)


def test_a_plan_date_converts_once_for_all_its_usd_buys():
    gw = eur_gateway()
    records: list = []
    broker = _broker(gw, records)
    buys = [
        _buy("plan-p1-2027-01-04-AAPL", "AAPL.US", 2.0, 200.0),
        _buy("plan-p1-2027-01-04-MSFT", "MSFT.US", 3.0, 100.0),
    ]
    broker.prefund(buys, "plan-p1-2027-01-04")
    for order in buys:
        broker.place_order(order)
    (fx,) = _cash_orders(gw)
    # 700 USD plus 1% at 1.1 USD per EUR: sell 643 EUR, once
    assert (fx.action, fx.total_quantity) == ("SELL", 643)
    assert [c.sec_type for c, _ in gw.sent] == ["CASH", "STK", "STK"]
    (rec,) = records
    assert rec["client_id"] == "plan-p1-2027-01-04/fx/USD"
    assert rec["foreign_amount"] == pytest.approx(707.0)


def test_dollars_already_held_shrink_the_one_conversion():
    gw = eur_gateway(usd=500.0)
    broker = _broker(gw, [])
    buys = [
        _buy("d-AAPL", "AAPL.US", 2.0, 200.0),
        _buy("d-MSFT", "MSFT.US", 3.0, 100.0),
    ]
    broker.prefund(buys, "d")
    (fx,) = _cash_orders(gw)
    # short 200 USD, plus 1%: 202 USD at 1.1 -> 184 EUR (rounded up)
    assert fx.total_quantity == 184


def test_enough_dollars_held_means_no_conversion():
    gw = eur_gateway(usd=5_000.0)
    broker = _broker(gw, [])
    broker.prefund([_buy("d-AAPL", "AAPL.US", 2.0, 200.0)], "d")
    assert _cash_orders(gw) == []


def test_a_date_sent_again_never_converts_twice():
    gw = eur_gateway()
    buys = [_buy("d-AAPL", "AAPL.US", 2.0, 200.0), _buy("d-MSFT", "MSFT.US", 3.0, 100.0)]
    _broker(gw, []).prefund(buys, "d")
    # a new process works the same date again
    again = _broker(gw, [])
    again.prefund(buys, "d")
    for order in buys:
        again.place_order(order)
    assert len(_cash_orders(gw)) == 1


def test_a_batch_conversion_that_does_not_fill_stops_every_buy():
    gw = eur_gateway(fill_price=None)
    funding = FxFunding(base_currency="EUR", settings=FxConversionSettings(fill_wait_seconds=0))
    broker = IbkrBroker(gw, mode="paper", fx_funding=funding, sleep=lambda _s: None)
    with pytest.raises(OrderRejectedError, match="conversion"):
        broker.prefund([_buy("d-AAPL", "AAPL.US", 2.0, 200.0)], "d")
    assert [c.sec_type for c, _ in gw.sent] == ["CASH"]


def test_a_buy_without_a_price_is_refused_before_any_conversion():
    gw = eur_gateway()
    broker = _broker(gw, [])
    with pytest.raises(OrderRejectedError, match="price"):
        broker.prefund([_buy("d-AAPL", "AAPL.US", 2.0, None)], "d")
    assert gw.sent == []


def test_without_convert_prefunding_does_nothing():
    gw = eur_gateway()
    IbkrBroker(gw, mode="paper").prefund([_buy("d-AAPL", "AAPL.US", 2.0, 200.0)], "d")
    assert gw.sent == []
