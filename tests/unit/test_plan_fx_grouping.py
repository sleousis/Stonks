"""A plan date converts at most once per currency for all its buys, and the
plan shows the smallest conversion fee first (REQ-LEAD-COST-3)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.types import Order
from stonks.execution.brokers.base import (
    BatchFunder,
    OrderRejectedError,
    StageRefusedError,
    broker_capabilities,
)
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.fx_conversion import FxConversionSettings, FxFunding, needs_by_currency
from stonks.portfolio.contributions import ContributionLine, ContributionPlan
from stonks.production import submit
from stonks.production.live.stage_guard import guard_live_stage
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


# ---- the submit window funds a plan date once --------------------------------------------


def _ticket(client_id: str, ticker: str, plan: str | None = "p1", side: str = "buy"):
    why = {"plan_id": plan, "due_date": "2027-01-04"} if plan else {}
    order = Order(client_id=client_id, ticker=ticker, side=side, quantity=1.0, decision_price=10.0,
                  decision_context=why)  # fmt: skip
    return SimpleNamespace(id=f"t-{client_id}", client_id=client_id, order=order)


class _Funder:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, list[str]]] = []
        self.error = error

    def prefund(self, orders, group_id):
        self.calls.append((group_id, [o.client_id for o in orders]))
        if self.error is not None:
            raise self.error


@pytest.fixture
def ended(monkeypatch):
    """The tickets the funding step ended, and no order sent before."""
    out: list[tuple[str, str]] = []
    monkeypatch.setattr(submit, "current_state", lambda _s, _c: None)
    monkeypatch.setattr(
        submit, "set_ticket_status", lambda _s, i, status, **_kw: out.append((i, status))
    )
    return out


def _fund(broker, tickets, halted=lambda _t: False):
    return submit._fund_plan_dates(None, broker, tickets, halted, SYSTEM_CLOCK)


def test_each_plan_date_is_funded_once_before_its_buys(ended):
    broker = _Funder()
    tickets = [
        _ticket("a", "AAPL.US"),
        _ticket("b", "MSFT.US"),
        _ticket("c", "SPY.US", plan="p2"),
        _ticket("d", "QQQ.US", plan=None),
        _ticket("e", "AAPL.US", side="sell"),
    ]
    assert _fund(broker, tickets) == {}
    assert broker.calls == [("plan-p1-2027-01-04", ["a", "b"]), ("plan-p2-2027-01-04", ["c"])]


def test_a_refused_conversion_ends_every_buy_of_that_date_only(ended):
    broker = _Funder(OrderRejectedError("the conversion did not fill"))
    assert _fund(broker, [_ticket("a", "AAPL.US"), _ticket("b", "MSFT.US")]) == {
        "t-a": "failed",
        "t-b": "failed",
    }
    assert ended == [("t-a", "failed"), ("t-b", "failed")]


def test_a_broker_that_does_not_answer_leaves_the_buys_for_the_next_pass(ended):
    assert _fund(_Funder(TimeoutError("no answer")), [_ticket("a", "AAPL.US")]) == {"t-a": "held"}
    assert ended == []


def test_a_halted_date_converts_nothing(ended):
    broker = _Funder()
    assert _fund(broker, [_ticket("a", "AAPL.US")], halted=lambda _t: True) == {}
    assert broker.calls == []


def test_a_broker_that_converts_nothing_is_not_asked(ended):
    assert _fund(object(), [_ticket("a", "AAPL.US")]) == {}


def test_a_book_that_may_not_open_positions_converts_nothing():
    broker = _Funder()
    broker.place_order = lambda _o: None  # type: ignore[attr-defined]
    broker.real_money = True  # type: ignore[attr-defined]
    guard_live_stage(broker, lambda: "broker_paper")
    with pytest.raises(StageRefusedError):
        broker.prefund([_buy("d", "AAPL.US", 1.0, 10.0)], "d")
    assert broker.calls == []


# ---- what a conversion really cost (REQ-LEAD-COST-4) -------------------------------------


def _reported(monkeypatch, amount: float | None) -> list:
    gw = eur_gateway()
    if amount is not None:
        real = gw.executions

        def executions():
            return [
                replace(e, commission=amount, commission_currency="EUR")
                if e.contract.sec_type == "CASH"
                else e
                for e in real()
            ]

        monkeypatch.setattr(gw, "executions", executions)
    records: list = []
    _broker(gw, records).prefund([_buy("d-AAPL", "AAPL.US", 2.0, 200.0)], "d")
    return records


def test_the_brokers_own_commission_is_kept_with_the_conversion(monkeypatch):
    [rec] = _reported(monkeypatch, 1.85)
    assert (rec["commission"], rec["commission_currency"]) == (1.85, "EUR")


def test_a_commission_that_was_not_reported_is_left_out(monkeypatch):
    [rec] = _reported(monkeypatch, None)
    assert "commission" not in rec and rec["status"] == "filled"
