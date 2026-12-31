"""What a portfolio chose for its coins (REQ-LEAD-COIN-1, -13): the currency
they trade in, the fees they pay, and what a coin's name says about its
price."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from stonks.accounts import DEFAULT_PORTFOLIO_ID, AccountsError, NotFound, Scope
from stonks.accounts.coins import coin_costs, coin_quote, coin_settings, save_coin_settings
from stonks.accounts.models import DEFAULT_OWNER_ID, Role
from stonks.backtest.costs import CostModelSettings
from stonks.backtest.crypto_fees import exchange_fees
from stonks.config import RiskPolicy
from stonks.core.types import Portfolio
from stonks.fx.units import _stored_codes
from stonks.production.rules import registered_rules
from tests.fixtures.risk_rules import buy, context, sell

NOW = datetime(2026, 3, 2, 12, tzinfo=UTC)
ME = Scope.service("test")
PRICES = {"BTC-EUR.CC": 50_000.0, "BTC-USD.CC": 55_000.0, "ETH-USD.CC": 2_000.0, "A.US": 10.0}


@pytest.fixture
def state(tmp_path):
    from stonks.store.state import SqliteState

    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


def choose(state, **more):
    from stonks.accounts import PortfolioRepository

    owner = PortfolioRepository(state).get(ME, DEFAULT_PORTFOLIO_ID).owner_id
    assert owner == DEFAULT_OWNER_ID
    kept = {"quote_currency": None, "fee_route": None} | more
    return save_coin_settings(
        state, Scope(owner, Role.ADMIN), DEFAULT_PORTFOLIO_ID, **kept, now=NOW
    )


@pytest.mark.parametrize(
    ("ticker", "quote"),
    [("BTC-EUR.CC", "EUR"), ("BTC-USDC.CC", "USDC"), ("AAPL.US", None), ("BTC-EUR", None)],
)
def test_the_name_of_a_coin_says_its_currency(ticker, quote):
    assert coin_quote(ticker) == quote


def test_nothing_is_chosen_until_the_trader_chooses(state):
    found = coin_settings(state, DEFAULT_PORTFOLIO_ID)
    assert (found.quote_currency, found.fee_route, found.exchange) == (None, None, None)
    costs = CostModelSettings()
    assert coin_costs(state, DEFAULT_PORTFOLIO_ID, costs) is costs
    assert coin_costs(state, DEFAULT_PORTFOLIO_ID, None) is None


def test_the_choice_is_kept_and_its_fees_are_paid(state):
    choose(state, quote_currency="EUR", fee_route="kraken")
    assert coin_settings(state, DEFAULT_PORTFOLIO_ID).quote_currency == "EUR"
    costs = coin_costs(state, DEFAULT_PORTFOLIO_ID, CostModelSettings())
    assert costs == CostModelSettings.for_crypto_exchange("kraken", base=CostModelSettings())
    assert exchange_fees("kraken").taker_bps == 80.0
    assert state.sql("SELECT 1 FROM audit_log WHERE action = 'portfolio.coin_settings'")


@pytest.mark.parametrize("bad", [{"quote_currency": "USDC"}, {"fee_route": "nobody"}])
def test_a_choice_nobody_offers_is_refused(state, bad):
    with pytest.raises(AccountsError):
        choose(state, **bad)


def test_another_persons_portfolio_is_not_found(state):
    with pytest.raises(NotFound, match="not found"):
        save_coin_settings(
            state, Scope("someone-else", Role.TRADER), DEFAULT_PORTFOLIO_ID,
            quote_currency="EUR", fee_route=None, now=NOW,
        )  # fmt: skip


def _rule():
    return next(r for r in registered_rules() if r.name == "coin_currency")


def test_a_coin_in_another_currency_is_never_opened_and_can_be_sold():
    held = {"ETH-USD.CC": 2.0}
    ctx = replace(
        context(Portfolio(cash=1e6, positions=held), PRICES, RiskPolicy()), coin_currency="EUR"
    )
    orders = [buy("BTC-EUR.CC", 1), buy("BTC-USD.CC", 1), buy("A.US", 1), sell("ETH-USD.CC", 1)]
    kept, adjusted = _rule().apply(orders, ctx)
    assert {o.ticker for o in kept} == {"BTC-EUR.CC", "A.US", "ETH-USD.CC"}
    assert "priced in USD" in adjusted[0].reason


def test_with_no_currency_chosen_the_rule_does_nothing():
    ctx = context(Portfolio(cash=1e6), PRICES, RiskPolicy())
    orders = [buy("BTC-USD.CC", 1), buy("BTC-EUR.CC", 1)]
    kept, adjusted = _rule().apply(orders, ctx)
    assert (len(kept), adjusted) == (2, [])


class _Lake:
    def sql(self, *_):
        import pandas as pd

        return pd.DataFrame({"id": ["BTC-EUR.CC", "A.US"], "currency": ["USD", "USD"]})


def test_a_coins_own_name_wins_over_what_a_vendor_filed():
    codes = _stored_codes(_Lake(), ["BTC-EUR.CC", "ETH-USDC.CC", "A.US"])
    assert codes == {"BTC-EUR.CC": "EUR", "ETH-USDC.CC": "USDC", "A.US": "USD"}
