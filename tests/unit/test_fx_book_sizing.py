"""FX-aware sizing and live caps in the book's currency (REQ-PORT-CON-19,
REQ-PORT-PRE-15, REQ-PORT-CC-2).

A book's cash is in its own currency. An instrument quoted in another
currency is sized with the FX rate known at the decision, the orders leave
the pipeline in the instrument's currency again, and an opening order with
no rate is dropped with the currency named.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from stonks.config import RiskPolicy
from stonks.core.entries import PositionEntry
from stonks.core.types import Order, Portfolio
from stonks.execution.brokers.base import Quote
from stonks.fx import FxRates
from stonks.fx.book import BookFx, book_fx
from stonks.portfolio.pipeline import (
    BookInput,
    ConstructionSettings,
    MarketView,
    apply_book_risk,
    build_orders,
)
from stonks.production.live.context import LiveContext
from stonks.production.live.quotes import reference_price
from stonks.production.rules import registered_rules
from tests.fixtures.risk_rules import buy, context, policy, sell

AS_OF = date(2026, 3, 20)
#: One USD buys 0.8 EUR up to the decision; a later rate must never be read.
RATES = FxRates(
    [
        ("EUR", "USD", date(2026, 3, 19), 1.25),
        ("EUR", "USD", date(2026, 3, 23), 2.0),
    ]
)


def _equal(n: int = 2) -> ConstructionSettings:
    return ConstructionSettings(
        method="equal_weight_top_n", params={"n": n}, buffer_fraction=0.0, min_trade_weight=0.0
    )


# ---- the helper -------------------------------------------------------------------------


def test_book_fx_gives_each_ticker_its_rate_known_at_the_decision():
    fx = book_fx(
        {"US.US": "USD", "EU.XETRA": "EUR", "JP.T": "JPY"},
        ["US.US", "EU.XETRA", "JP.T", "NOCCY"],
        "EUR",
        RATES,
        AS_OF,
    )
    assert fx.currency == "EUR" and fx.day == AS_OF
    assert fx.rates["US.US"] == pytest.approx(0.8)  # 1 / 1.25, not the later 2.0
    assert fx.rates["EU.XETRA"] == 1.0
    assert fx.rates["NOCCY"] == 1.0  # no stated currency: the book's own
    assert fx.missing == {"JP.T": "JPY"}
    assert fx.rate("JP.T") is None
    assert fx.reason("JP.T") == "no FX rate from JPY to EUR on or before 2026-03-20"


def test_book_fx_is_none_without_any_rates_or_book_currency():
    assert book_fx({}, ["A"], None, RATES, AS_OF) is None
    assert book_fx({"A": "USD"}, ["A"], "EUR", None, AS_OF) is None


# ---- the pipeline (CON-19) ------------------------------------------------------------


def _market(**kw) -> MarketView:
    kw.setdefault("currencies", {"US.US": "USD", "EU.XETRA": "EUR"})
    kw.setdefault("fx", RATES)
    return MarketView(as_of=AS_OF, prices={"US.US": 100.0, "EU.XETRA": 50.0}, **kw)


def test_a_foreign_ticker_is_sized_with_the_rate_known_at_the_decision():
    """10,000 EUR, half each: 5,000 EUR of a 100 USD stock at 0.8 EUR per
    USD is 62.5 shares, not the 50 a USD price read as EUR would give."""
    result = build_orders(
        {"a": {"US.US": 0.3, "EU.XETRA": 0.2}},
        BookInput(portfolio=Portfolio(cash=10_000.0), construction=_equal(), currency="EUR"),
        _market(),
    )
    got = {o.ticker: o.quantity for o in result.orders}
    assert got["US.US"] == pytest.approx(62.5)
    assert got["EU.XETRA"] == pytest.approx(100.0)
    assert result.fx_missing == {}


def test_orders_leave_the_pipeline_priced_in_the_instruments_currency():
    class LimitBuyer:
        def decide(self, my_picks, portfolio, prices, as_of):
            return [
                Order(
                    client_id="x",
                    ticker=t,
                    side="buy",
                    quantity=portfolio.cash / prices[t] / 2,
                    order_type="limit",
                    limit_price=prices[t],
                    decision_price=prices[t],
                )
                for _, t in my_picks
            ]

    result = build_orders(
        {"a": {"US.US": 0.3}},
        BookInput(portfolio=Portfolio(cash=10_000.0), currency="EUR"),
        _market(),
        strategies=lambda _sid: LimitBuyer(),
    )
    [order] = result.orders
    assert order.quantity == pytest.approx(62.5)  # sized at 80 EUR
    assert order.limit_price == pytest.approx(100.0)  # sent at 100 USD
    assert order.decision_price == pytest.approx(100.0)


def test_a_strategy_reads_what_it_paid_in_the_money_of_the_prices():
    """REQ-FLOW-BLOCK-18: the price paid and the price now go through one
    rate, so a currency move alone never reaches a stop."""
    seen = {}

    class Reader:
        def decide(self, my_picks, portfolio, prices, as_of):
            seen.update(entries=portfolio.entries, prices=prices)
            return []

    paid = PositionEntry(110.0, datetime(2026, 3, 2))
    pence = PositionEntry(40.0, datetime(2026, 3, 3), unit=0.01)
    book = Portfolio(
        cash=0.0,
        positions={"US.US": 1.0, "EU.XETRA": 1.0},
        entries={"US.US": paid, "EU.XETRA": pence},
    )
    build_orders(
        {"a": {"US.US": 0.3}},
        BookInput(portfolio=book, currency="EUR"),
        _market(),
        strategies=lambda _sid: Reader(),
    )
    entry = seen["entries"]["US.US"]
    assert entry.price / seen["prices"]["US.US"] == pytest.approx(110.0 / 100.0)
    assert (entry.unit, entry.opened_at) == (pytest.approx(0.8), paid.opened_at)
    assert seen["entries"]["EU.XETRA"] == pence
    assert book.entries == {"US.US": paid, "EU.XETRA": pence}, "the book keeps its own money"


def test_an_opening_order_with_no_rate_is_dropped_with_the_currency_named():
    result = build_orders(
        {"a": {"US.US": 0.3, "EU.XETRA": 0.2}},
        BookInput(portfolio=Portfolio(cash=10_000.0), construction=_equal(), currency="GBP"),
        _market(currencies={"US.US": "USD", "EU.XETRA": "JPY"}),
    )
    # GBP has no rate at all here: both opening orders go, each currency named
    assert result.orders == []
    assert result.fx_missing == {"EU.XETRA": "JPY", "US.US": "USD"}


def test_a_closing_order_with_no_rate_still_goes():
    book = Portfolio(cash=0.0, positions={"EU.XETRA": 10.0})
    result = build_orders(
        {"a": {"US.US": 0.3}},
        BookInput(portfolio=book, construction=_equal(1), currency="USD"),
        _market(currencies={"US.US": "USD", "EU.XETRA": "JPY"}),
    )
    sells = [o for o in result.orders if o.side == "sell"]
    assert [(o.ticker, o.quantity) for o in sells] == [("EU.XETRA", 10.0)]


def test_without_a_book_currency_nothing_changes():
    plain = build_orders(
        {"a": {"US.US": 0.3, "EU.XETRA": 0.2}},
        BookInput(portfolio=Portfolio(cash=10_000.0), construction=_equal()),
        _market(),
    )
    got = {o.ticker: o.quantity for o in plain.orders}
    assert got["US.US"] == pytest.approx(50.0)


def test_the_risk_recheck_runs_in_the_book_currency_too():
    """``apply_book_risk`` takes orders in the instrument's currency and
    gives them back so, clipping in the book's currency in between."""
    book = BookInput(
        portfolio=Portfolio(cash=10_000.0),
        risk=RiskPolicy(max_weight_per_ticker=0.08),
        currency="EUR",
    )
    order = Order(client_id="x", ticker="US.US", side="buy", quantity=50.0, limit_price=100.0)
    [kept] = apply_book_risk([order], book, _market()).orders
    assert kept.quantity == pytest.approx(10.0)  # 800 EUR at 80 EUR a share
    assert kept.limit_price == pytest.approx(100.0)


# ---- live caps in the book's currency (PRE-15) --------------------------------------------


def _caps(**kw) -> RiskPolicy:
    return policy(live_notional_caps={"max_order_notional": 800.0, "max_day_notional": None, **kw})


def _quote(last: float, bid: float | None = None, ask: float | None = None) -> Quote:
    return Quote(
        ticker="US.US", last=last, bid=bid, ask=ask, as_of=datetime(2026, 3, 20, 15), delayed=False
    )


def _rule():
    return next(r for r in registered_rules() if r.name == "live_notional_caps")


def _fx(rates: dict[str, float], missing: dict[str, str] | None = None) -> BookFx:
    return BookFx(currency="EUR", day=AS_OF, rates=rates, missing=missing or {})


def test_live_caps_value_an_order_in_the_portfolio_currency():
    """A 100 USD quote at 0.8 EUR per USD is 80 EUR: an 800 EUR cap holds
    10 shares, not the 8 the USD price would allow."""
    ctx = context(
        Portfolio(cash=1e6),
        {"US.US": 80.0},  # the close, already in EUR
        _caps(),
        live=LiveContext(portfolio_id="pf", allocation=1e6, quotes={"US.US": _quote(100.0)}),
        fx=_fx({"US.US": 0.8}),
    )
    kept, _ = _rule().apply([buy("US.US", 50.0)], ctx)
    assert kept[0].quantity == pytest.approx(10.0)


def test_live_caps_drop_an_opening_order_with_no_rate_and_keep_a_close():
    book = Portfolio(cash=1e6, positions={"JP.T": 5.0})
    ctx = context(
        book,
        {"JP.T": 1_000.0},
        _caps(),
        live=LiveContext(portfolio_id="pf", allocation=1e6),
        fx=_fx({}, {"JP.T": "JPY"}),
    )
    kept, adj = _rule().apply([sell("JP.T", 5.0, 1), buy("JP.T", 1.0, 2)], ctx)
    assert [o.side for o in kept] == ["sell"]
    assert adj[0].reason == "no FX rate from JPY to EUR on or before 2026-03-20"


def test_reference_price_converts_a_live_quote_into_the_book_currency():
    ctx = context(
        Portfolio(cash=1e6),
        {"US.US": 80.0},
        policy(),
        live=LiveContext(portfolio_id="pf", quotes={"US.US": _quote(100.0, 99.0, 101.0)}),
        fx=_fx({"US.US": 0.8}),
    )
    ref = reference_price(ctx, "US.US")
    assert ref is not None
    assert (ref.price, ref.bid, ref.ask) == pytest.approx((80.0, 79.2, 80.8))
