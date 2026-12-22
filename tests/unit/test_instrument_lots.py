"""Per-instrument lot answers from a broker (REQ-LEAD-BUY-7, P21).

A broker says per instrument whether it takes fractions, the smallest
order and the step. Sizing uses that answer, and an instrument the broker
gave no answer for trades in whole shares."""

from __future__ import annotations

import pytest

from stonks.core.types import Order
from stonks.portfolio.lots import (
    InstrumentLot,
    LotSettings,
    book_lot_rule,
    broker_lot_profile,
)

PRICES = {"AAPL.US": 200.0, "MSFT.US": 400.0, "TINY.US": 2.0}
CLASSES = {"AAPL.US": "equity", "MSFT.US": "equity", "TINY.US": "equity"}


def _buy(ticker: str, qty: float) -> Order:
    return Order(client_id=f"c:{ticker}", ticker=ticker, side="buy", quantity=qty)


class _Broker:
    """A broker that answers per instrument."""

    def __init__(self, answers: dict[str, InstrumentLot | None]) -> None:
        self.answers = answers
        self.asked: list[list[str]] = []

    def lot_specs(self, tickers):
        self.asked.append(list(tickers))
        return {t: a for t, a in self.answers.items() if t in tickers and a is not None}


def test_etoro_is_named_and_unknown_brokers_trade_whole_shares():
    assert broker_lot_profile("etoro") == "whole_shares"
    assert broker_lot_profile("someone_new") == "whole_shares"


def test_a_fractional_answer_keeps_the_fraction_on_a_whole_share_profile():
    rule = (
        LotSettings(profile="whole_shares")
        .rule()
        .with_instruments({"AAPL.US": InstrumentLot(fractional=True)})
    )
    out = rule.size([_buy("AAPL.US", 2.5), _buy("MSFT.US", 2.5)], {}, PRICES, CLASSES)
    assert {o.ticker: o.quantity for o in out.orders} == {"AAPL.US": 2.5, "MSFT.US": 2.0}


def test_a_step_rounds_down_to_the_step():
    rule = (
        LotSettings()
        .rule()
        .with_instruments({"AAPL.US": InstrumentLot(fractional=True, step=0.01)})
    )
    (order,) = rule.size([_buy("AAPL.US", 1.23789)], {}, PRICES, CLASSES).orders
    assert order.quantity == pytest.approx(1.23)


def test_a_whole_answer_rounds_on_a_fractional_profile():
    rule = (
        LotSettings(profile="fractional")
        .rule()
        .with_instruments({"AAPL.US": InstrumentLot(fractional=False)})
    )
    (order,) = rule.size([_buy("AAPL.US", 2.7)], {}, PRICES, CLASSES).orders
    assert order.quantity == 2.0


def test_below_the_smallest_order_is_skipped_by_quantity_and_by_money():
    rule = (
        LotSettings()
        .rule()
        .with_instruments(
            {
                "AAPL.US": InstrumentLot(fractional=True, min_quantity=0.5),
                "TINY.US": InstrumentLot(fractional=True, min_notional=10.0),
            }
        )
    )
    out = rule.size([_buy("AAPL.US", 0.4), _buy("TINY.US", 4.0)], {}, PRICES, CLASSES)
    assert out.orders == []
    assert {c.ticker for c in out.skipped} == {"AAPL.US", "TINY.US"}


def test_a_full_exit_keeps_its_exact_quantity_whatever_the_answer():
    rule = LotSettings().rule().with_instruments({"AAPL.US": InstrumentLot(fractional=False)})
    sell = Order(client_id="s", ticker="AAPL.US", side="sell", quantity=2.5)
    (order,) = rule.size([sell], {"AAPL.US": 2.5}, PRICES, CLASSES).orders
    assert order.quantity == 2.5


def test_book_rule_asks_the_broker_and_unknown_answers_are_whole_shares():
    broker = _Broker({"AAPL.US": InstrumentLot(fractional=True), "MSFT.US": None})
    rule = book_lot_rule(LotSettings(profile="fractional").rule(), broker, ["AAPL.US", "MSFT.US"])
    assert broker.asked == [["AAPL.US", "MSFT.US"]]
    out = rule.size([_buy("AAPL.US", 1.5), _buy("MSFT.US", 1.5)], {}, PRICES, CLASSES)
    assert {o.ticker: o.quantity for o in out.orders} == {"AAPL.US": 1.5, "MSFT.US": 1.0}


def test_book_rule_without_a_broker_answer_keeps_the_rule():
    base = LotSettings(profile="fractional").rule()
    assert book_lot_rule(base, None, ["AAPL.US"]) is base
    assert book_lot_rule(base, object(), ["AAPL.US"]) is base


def test_a_broker_that_fails_to_answer_gives_whole_shares():
    class Broken:
        def lot_specs(self, tickers):
            raise RuntimeError("down")

    rule = book_lot_rule(LotSettings(profile="fractional").rule(), Broken(), ["AAPL.US"])
    (order,) = rule.size([_buy("AAPL.US", 1.5)], {}, PRICES, CLASSES).orders
    assert order.quantity == 1.0


def test_spec_names_what_sizing_uses():
    rule = LotSettings(profile="whole_shares").rule()
    assert rule.spec("AAPL.US", "equity") == InstrumentLot(fractional=False, step=1.0)
    assert rule.spec("BTC-USD.CC", "crypto") == InstrumentLot(fractional=True)


def test_a_lazy_rule_asks_only_for_the_tickers_it_orders():
    broker = _Broker({"AAPL.US": InstrumentLot(fractional=True)})
    rule = book_lot_rule(LotSettings(profile="fractional").rule(), broker)
    assert broker.asked == []
    out = rule.size([_buy("AAPL.US", 1.5), _buy("MSFT.US", 1.5)], {}, PRICES, CLASSES)
    assert broker.asked == [["AAPL.US", "MSFT.US"]]
    assert {o.ticker: o.quantity for o in out.orders} == {"AAPL.US": 1.5, "MSFT.US": 1.0}
