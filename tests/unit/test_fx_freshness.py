"""A rate more than one trading day old measures no limit: the live caps and
the capital ramp refuse new orders and name the pair (REQ-EXEC-SAFE-14)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.core.types import Portfolio
from stonks.execution.brokers.base import LiveAccountState
from stonks.fx import FxRates
from stonks.fx.book import BookFx, book_fx, load_book_fx
from stonks.fx.freshness import pair_problem, rate_age
from stonks.portfolio.pipeline import BookInput, ConstructionSettings, MarketView, build_orders
from stonks.production.live.allocation import set_allocation
from stonks.production.live.context import LiveContext, build_live_context, sent_notional_today
from stonks.production.rules import registered_rules
from tests.fixtures.risk_rules import buy, context, policy, sell

FRI, MON = date(2026, 3, 20), date(2026, 3, 23)
STALE = "the FX rate from USD to EUR is from 2026-03-18, more than 1 trading day old"


def _rates(*days: tuple[date, float]) -> FxRates:
    return FxRates([("EUR", "USD", d, r) for d, r in days])


def _rule(name: str):
    return next(r for r in registered_rules() if r.name == name)


# ---- how old a rate is --------------------------------------------------------------


@pytest.mark.parametrize(
    ("rate_day", "on", "age"),
    [
        (FRI, FRI, 0),
        (FRI, date(2026, 3, 22), 0),  # Sunday: no session since
        (FRI, MON, 1),
        (date(2026, 3, 19), MON, 2),
        (date(2026, 12, 24), date(2026, 12, 28), 1),  # Christmas Day does not count
        (date(2025, 12, 31), date(2026, 1, 2), 1),  # nor New Year's Day
    ],
)
def test_the_age_of_a_rate_counts_trading_days(rate_day, on, age):
    assert rate_age(rate_day, on) == age


def test_the_problem_names_the_pair():
    old = _rates((date(2026, 3, 18), 1.25))
    assert pair_problem(old, "USD", "EUR", FRI) == STALE
    assert (
        pair_problem(old, "JPY", "EUR", FRI) == "no FX rate from JPY to EUR on or before 2026-03-20"
    )
    assert pair_problem(old, "EUR", "EUR", FRI) is None
    assert pair_problem(_rates((date(2026, 3, 19), 1.25)), "USD", "EUR", FRI) is None


def test_pence_are_pounds():
    rates = FxRates([("EUR", "GBP", FRI, 0.8)])
    assert pair_problem(rates, "GBX", "GBP", FRI) is None
    assert pair_problem(rates, "GBX", "EUR", FRI) is None


# ---- the sizing pipeline ------------------------------------------------------------


def _old_fx() -> BookFx:
    fx = book_fx({"US.US": "USD"}, ["US.US"], "EUR", _rates((date(2026, 3, 18), 1.25)), FRI)
    assert fx is not None
    return fx


def test_a_stale_rate_still_values_a_holding_and_opens_nothing():
    fx = _old_fx()
    assert fx.rate("US.US") == pytest.approx(0.8)
    assert fx.problem("US.US") == STALE
    market = MarketView(
        as_of=FRI,
        prices={"US.US": 100.0, "EU.XETRA": 50.0},
        currencies={"US.US": "USD", "EU.XETRA": "EUR"},
        fx=_rates((date(2026, 3, 18), 1.25)),
    )
    one = ConstructionSettings(method="equal_weight_top_n", params={"n": 1}, buffer_fraction=0.0)

    def orders(pick: str, held: dict[str, float]):
        book = Portfolio(cash=1e5, positions=held)
        return build_orders(
            {"a": {pick: 0.3}},
            BookInput(portfolio=book, construction=one, currency="EUR"),
            market,
        )

    result = orders("US.US", {})
    assert result.orders == [] and result.fx_missing == {}  # it has a rate, an old one
    [cut] = [a for a in result.adjustments if a.rule == "fx_rate"]
    assert (cut.ticker, cut.adjusted_quantity, cut.reason) == ("US.US", 0.0, STALE)
    sells = [o for o in orders("EU.XETRA", {"US.US": 5.0}).orders if o.side == "sell"]
    assert [(o.ticker, o.quantity) for o in sells] == [("US.US", 5.0)]


# ---- the live rules -----------------------------------------------------------------


def test_the_live_caps_refuse_an_open_on_a_stale_rate():
    ctx = context(
        Portfolio(cash=1e6, positions={"US.US": 5.0}),
        {"US.US": 80.0},
        policy(),
        live=LiveContext(portfolio_id="pf", allocation=1e6),
        fx=_old_fx(),
    )
    kept, adj = _rule("live_notional_caps").apply([sell("US.US", 5.0), buy("US.US", 1.0)], ctx)
    assert [o.side for o in kept] == ["sell"]
    assert adj[0].reason == STALE


def test_the_live_caps_name_the_pair_when_todays_orders_cannot_be_valued():
    ctx = context(
        Portfolio(cash=1e6),
        {"EU.XETRA": 10.0},
        policy(),
        live=LiveContext(
            portfolio_id="pf", allocation=1e6, sent_today=float("inf"), sent_problem=STALE
        ),
    )
    kept, adj = _rule("live_notional_caps").apply([buy("EU.XETRA", 1.0)], ctx)
    assert kept == []
    assert adj[0].reason == f"today's orders cannot be valued: {STALE}"


RAMP = policy(capital_ramp={"enabled": True})


def test_the_ramp_opens_nothing_while_a_holding_has_a_stale_rate():
    ctx = context(
        Portfolio(cash=1e6, positions={"US.US": 5.0}),
        {"US.US": 80.0, "EU.XETRA": 10.0},
        RAMP,
        live=LiveContext(portfolio_id="pf", allocation=1e6),
        fx=_old_fx(),
    )
    kept, adj = _rule("capital_ramp").apply([sell("US.US", 2.0), buy("EU.XETRA", 1.0)], ctx)
    assert [o.side for o in kept] == ["sell"]
    assert adj[0].reason.startswith(STALE)


def test_the_ramp_opens_nothing_when_the_allocation_cannot_be_converted():
    live = LiveContext(portfolio_id="pf", allocation=1e6, allocation_problem=STALE)
    ctx = context(Portfolio(cash=1e6), {"EU.XETRA": 10.0}, RAMP, live=live)
    kept, adj = _rule("capital_ramp").apply([buy("EU.XETRA", 1.0)], ctx)
    assert kept == [] and adj[0].reason.startswith(STALE)


# ---- the live context ---------------------------------------------------------------


def _fx_row(lake, day: date, rate: float) -> None:
    lake.con.execute(
        "INSERT INTO fx_rates VALUES ('EUR', 'USD', ?, ?, 'test')", [day.isoformat(), rate]
    )


def _account(currency: str) -> LiveAccountState:
    return LiveAccountState(
        equity=1_000.0,
        cash=1_000.0,
        settled_cash=1_000.0,
        available_funds=1_000.0,
        buying_power=1_000.0,
        currency=currency,
        account_type="cash",
    )


class _Broker:
    def account_state(self) -> LiveAccountState:
        return _account("USD")


def test_the_allocation_is_compared_in_the_portfolios_currency(state, lake):
    set_allocation(state, "pf_default", 1_000.0, currency="USD", actor="user:t", reason="start")
    _fx_row(lake, date(2026, 3, 19), 1.25)
    live = build_live_context(state, "pf_default", FRI, lake=lake, currency="EUR")
    assert live.allocation == pytest.approx(800.0) and live.allocation_problem is None
    later = build_live_context(state, "pf_default", MON, lake=lake, currency="EUR")
    assert later.allocation_problem is not None and "USD to EUR" in later.allocation_problem


def test_a_stale_rate_leaves_the_day_caps_no_room_and_names_the_pair(state, lake):
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, currency) VALUES ('A.US', 'equity', 'USD')"
    )
    _fx_row(lake, date(2026, 3, 18), 1.25)
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at, updated_at,"
        " decision_price, portfolio_id, state) VALUES ('a', 'A.US', 'buy', 10, 'market',"
        " 'pending', '2026-03-20T10:00:00+00:00', '2026-03-20T10:00:00+00:00', 20, 'pf_default', 'submitted')"
    )
    assert sent_notional_today(state, FRI) == 200.0
    live = build_live_context(state, "pf_default", FRI, lake=lake, currency="EUR")
    assert live.sent_today == float("inf")
    assert live.sent_problem == STALE


def test_load_book_fx_reads_only_what_was_known(lake):
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, currency) VALUES ('A.US', 'equity', 'USD')"
    )
    assert load_book_fx(lake, ["A.US"], "USD", FRI) is None  # nothing to convert
    _fx_row(lake, FRI, 1.25)
    _fx_row(lake, MON, 2.0)
    fx = load_book_fx(lake, ["A.US"], "EUR", FRI)
    assert fx is not None and fx.rate("A.US") == pytest.approx(0.8)


def test_an_unreadable_lake_opens_nothing():
    fx = load_book_fx(object(), ["A.US"], "EUR", FRI)
    assert fx is not None and fx.problem("A.US") is not None
