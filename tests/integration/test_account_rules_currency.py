"""A live book's account rules when it trades in other currencies: cash in one
currency is only ever compared with prices in the same one. Each case runs the
path a decision takes (the live context, the sizing pipeline, the rule)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pytest

from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.core.types import Order, Portfolio
from stonks.execution.brokers.base import LiveAccountState, MarginPreview
from stonks.fx import load_fx_rates
from stonks.fx.units import instrument_currencies
from stonks.portfolio.pipeline import BookInput, MarketView, apply_book_risk
from stonks.production.live.context import build_live_context
from stonks.production.rules import RiskContext
from stonks.production.rules._account_settings import AccountRulesSettings
from tests.fixtures.risk_rules import policy

PF = "pf_default"
DAY = date(2026, 9, 28)  # a Monday
FRIDAY = date(2026, 9, 25)
ON = AccountRulesSettings(enabled=True, margin_accounts=True, margin_buffer=0.0)
#: The account rules on their own: no order cap cuts first, and the band's
#: limit sits on the reference price, so the numbers below are round.
RULES = policy(
    account_rules={"enabled": True, "margin_accounts": True, "margin_buffer": 0.0},
    price_band={"delayed_band_pct": 1e-9},
    live_notional_caps={"max_order_notional": 1e7, "max_day_notional": 1e7},
)
#: Euros per unit.
EUR_PER = {"USD": 0.92, "JPY": 0.0062, "GBP": 1.15}
CURRENCIES = {
    "SAP.XETRA": "EUR",
    "AAPL.US": "USD",
    "7203.TSE": "JPY",
    "6758.TSE": "JPY",
    "VOD.LSE": "GBX",  # the lake quotes London in pence, production reads pounds
}
PRICES = {
    "SAP.XETRA": 200.0,
    "AAPL.US": 100.0,
    "7203.TSE": 3_000.0,
    "6758.TSE": 4_000.0,
    "VOD.LSE": 0.8,
}


@dataclass
class _Broker:
    """A broker that reports one account and prices the what-if margin."""

    cash: float
    held: dict[str, float]
    settled: float | None = None
    currency: str = "EUR"
    kind: str = "cash"
    asked: list[Order] = field(default_factory=list)

    def fetch_portfolio(self) -> Portfolio:
        return Portfolio(cash=self.cash)

    def place_order(self, order: Order) -> None:
        return None

    def reconcile(self) -> list[object]:
        return []

    def fetch_account(self) -> LiveAccountState:
        return LiveAccountState(
            equity=self.cash,
            cash=self.cash,
            settled_cash=self.cash if self.settled is None else self.settled,
            available_funds=self.cash,
            buying_power=self.cash,
            currency=self.currency,
            account_type=self.kind,  # type: ignore[arg-type]
            cash_by_currency=self.held,
            reported_type=self.kind,  # type: ignore[arg-type]
        )

    def what_if(self, order: Order) -> MarginPreview:
        self.asked.append(order)
        return MarginPreview(order.client_id, 0.0, 0.0, self.cash, None)


@pytest.fixture
def book(state, lake):
    return _Book(state, lake)


class _Book:
    def __init__(self, state, lake) -> None:
        self.state, self.lake = state, lake
        for ticker, currency in CURRENCIES.items():
            lake.con.execute(
                "INSERT INTO instruments (id, asset_class, currency) VALUES (?, 'equity', ?)",
                [ticker, currency],
            )
        self.profile()

    def profile(self, base: str = "EUR", **kw) -> None:
        kw.setdefault("jurisdiction", "eu")
        set_profile(
            self.state, AccountProfile(portfolio_id=PF, base_currency=base, **kw), actor="user:t"
        )

    def rates(self, day: date = DAY, **per: float) -> None:
        for code, rate in (per or EUR_PER).items():
            self.lake.con.execute(
                "INSERT INTO fx_rates VALUES (?, 'EUR', ?, ?, 'test')",
                [code, day.isoformat(), rate],
            )

    def sale(self, ticker: str, qty: float, price: float, day: date = DAY) -> None:
        """A sale booked on ``day``, whose cash has not settled yet."""
        self.state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id)"
            " VALUES ('sold', ?, 'sell', ?, 'market', 'filled', 'x', 'x', ?)",
            [ticker, qty, PF],
        )
        self.state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES ('sold', ?, ?, ?, 0, ?, ?)",
            [ticker, qty, price, f"{day.isoformat()}T07:00:00+00:00", PF],
        )

    def run(self, broker: _Broker, *orders: Order, base: str = "EUR", held=None):
        """``orders`` as the live book sends them, and what the account rules
        said: ``({ticker: quantity}, [(rule, reason)])``."""
        prices = {o.ticker: PRICES[o.ticker] for o in orders}
        live = build_live_context(
            self.state, PF, DAY, broker=broker, tickers=sorted(prices), lake=self.lake,
            account_settings=ON, currency=base,
        )  # fmt: skip
        currencies = instrument_currencies(self.lake, prices)
        foreign = {c for c in currencies.values() if c != base}
        market = MarketView(
            as_of=DAY,
            prices=prices,
            currencies=currencies if foreign else {},
            fx=load_fx_rates(self.lake, end=DAY) if foreign else None,
        )
        portfolio = Portfolio(cash=1e7, positions=held or {})
        risk = RiskContext(
            portfolio=portfolio, prices=prices, asset_classes={}, policy=RULES,
            portfolio_id=PF, as_of=DAY, live=live,
        )  # fmt: skip
        result = apply_book_risk(
            list(orders),
            BookInput(portfolio=portfolio, risk=RULES, risk_context=risk, currency=base),
            market,
        )
        said = [
            (a.rule.removeprefix("account_rules."), a.reason)
            for a in result.adjustments
            if a.rule.startswith("account_rules.")
        ]
        return {o.client_id: o.quantity for o in result.orders}, said


def buy(ticker: str, qty: float, cid: str = "b", **kw) -> Order:
    return Order(client_id=cid, ticker=ticker, side="buy", quantity=qty, **kw)


# ---- a buy in a currency the account holds ------------------------------------------


@pytest.mark.parametrize(
    ("ticker", "held"), [("AAPL.US", {"USD": 1_000.0}), ("7203.TSE", {"JPY": 30_000.0})]
)
def test_a_buy_is_cut_to_the_shares_the_cash_in_its_currency_pays(book, ticker, held):
    book.rates()
    broker = _Broker(cash=50_000.0, held={"EUR": 40_000.0, **held})
    kept, said = book.run(broker, buy(ticker, 500.0))
    assert kept == {"b": pytest.approx(10.0)}  # 1,000 USD at 100, 30,000 JPY at 3,000
    assert said[-1][0] == "fx_funding"


def test_a_limit_order_is_cut_at_its_own_limit(book):
    book.rates()
    broker = _Broker(cash=50_000.0, held={"EUR": 40_000.0, "USD": 1_000.0})
    kept, _ = book.run(broker, buy("AAPL.US", 50.0, order_type="limit", limit_price=80.0))
    assert kept == {"b": pytest.approx(12.5)}


def test_each_buy_spends_the_currency_the_ones_before_left(book):
    book.rates()
    broker = _Broker(cash=50_000.0, held={"EUR": 40_000.0, "JPY": 100_000.0})
    kept, _ = book.run(broker, buy("7203.TSE", 20.0, "b1"), buy("6758.TSE", 50.0, "b2"))
    assert kept == {"b1": 20.0, "b2": pytest.approx(10.0)}  # 40,000 JPY left at 4,000


def test_settled_cash_pays_for_foreign_shares_at_their_worth_in_the_books_currency(book):
    book.rates()
    broker = _Broker(cash=920.0, held={"EUR": 0.0, "USD": 1_000.0})
    kept, said = book.run(broker, buy("AAPL.US", 12.0))
    assert kept == {"b": pytest.approx(10.0)}  # 920 EUR at 92 EUR a share
    assert said[0][0] == "settled_cash"


def test_a_conversion_is_sized_and_costed_in_its_own_two_currencies(book):
    book.rates()
    book.profile(fx_policy="convert")
    broker = _Broker(cash=50_000.0, held={"EUR": 50_000.0})
    kept, said = book.run(broker, buy("7203.TSE", 100.0))
    assert kept == {"b": 100.0}
    [(rule, note)] = said
    # 300,000 JPY and a 1% buffer, at 0.0062
    assert rule == "fx_funding"
    assert "converts about 1,878.60 EUR to 303,000.00 JPY" in note


def test_pence_and_pounds_are_one_currency(book):
    book.profile("GBP", jurisdiction="uk")
    broker = _Broker(cash=1_000.0, held={"GBP": 1_000.0}, currency="GBP")
    kept, said = book.run(broker, buy("VOD.LSE", 500.0), base="GBP")
    assert kept == {"b": 500.0} and said == []


def test_a_london_buy_spends_the_pounds_held(book):
    book.rates()
    broker = _Broker(cash=50_000.0, held={"EUR": 40_000.0, "GBP": 80.0})
    kept, _ = book.run(broker, buy("VOD.LSE", 500.0))
    assert kept == {"b": pytest.approx(100.0)}


# ---- sales that have not settled ----------------------------------------------------


def test_an_unsettled_sale_counts_at_its_worth_in_the_books_currency(book):
    book.rates()
    book.sale("7203.TSE", 100.0, 10_000.0)  # 1,000,000 JPY, 6,200 EUR
    broker = _Broker(cash=50_000.0, held={"EUR": 50_000.0})
    kept, said = book.run(broker, buy("SAP.XETRA", 300.0))
    assert kept == {"b": pytest.approx(219.0)}  # 43,800 EUR settled, at 200
    assert said == [("settled_cash", said[0][1])] and "43,800.00" in said[0][1]


def test_an_unsettled_london_sale_counts_in_pounds(book):
    book.profile("GBP", jurisdiction="uk")
    book.sale("VOD.LSE", 500.0, 0.8)
    broker = _Broker(cash=1_000.0, held={"GBP": 1_000.0}, currency="GBP")
    kept, _ = book.run(broker, buy("VOD.LSE", 2_000.0), base="GBP")
    assert kept == {"b": pytest.approx(750.0)}  # 600 GBP settled, at 0.80


@pytest.mark.parametrize("rates", ["none", "old"])
def test_an_unsettled_sale_with_no_current_rate_holds_buys_and_names_the_pair(book, rates):
    if rates == "old":
        book.rates(date(2026, 9, 23))
    book.sale("7203.TSE", 100.0, 10_000.0)
    broker = _Broker(cash=50_000.0, held={"EUR": 50_000.0})
    close = Order(client_id="s", ticker="SAP.XETRA", side="sell", quantity=5.0)
    kept, said = book.run(broker, buy("SAP.XETRA", 1.0), close, held={"SAP.XETRA": 5.0})
    assert kept == {"s": 5.0}
    assert len(said) == 1 and "JPY to EUR" in said[0][1]


# ---- an account in another currency than the portfolio ------------------------------


def test_the_accounts_own_currency_is_converted_too(book):
    book.rates()
    broker = _Broker(cash=1_000.0, held={"USD": 1_000.0, "EUR": 5_000.0}, currency="USD")
    kept, said = book.run(broker, buy("SAP.XETRA", 10.0))
    assert kept == {"b": pytest.approx(4.6)}  # 1,000 USD is 920 EUR, at 200
    assert said[0][0] == "settled_cash"


def test_an_account_with_no_rate_into_the_portfolios_currency_opens_nothing(book):
    broker = _Broker(cash=1_000.0, held={"USD": 1_000.0}, currency="USD")
    kept, said = book.run(broker, buy("SAP.XETRA", 1.0))
    assert kept == {} and "USD to EUR" in said[0][1]


# ---- margin accounts ----------------------------------------------------------------


def test_the_what_if_prices_an_order_in_its_own_currency(book):
    book.rates()
    book.profile(account_type="margin", fx_policy="convert")
    broker = _Broker(cash=50_000.0, held={"EUR": 50_000.0}, kind="margin")
    limit = buy("AAPL.US", 5.0, "limit", order_type="limit", limit_price=99.0)
    book.run(broker, buy("AAPL.US", 5.0, "market"), limit)
    asked = {o.client_id: o.limit_price for o in broker.asked}
    assert asked == {"market": pytest.approx(100.0), "limit": pytest.approx(99.0)}  # dollars
