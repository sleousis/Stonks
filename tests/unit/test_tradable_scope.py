"""REQ-EXEC-MAN-16: a book opens positions only in its asset classes and
markets. Closing always passes, and overrides only narrow the scope."""

from __future__ import annotations

from dataclasses import replace

import pytest
from pydantic import ValidationError

from stonks.core.instruments import market_of
from stonks.core.types import Portfolio
from stonks.production.manual import ManualOrderRefused, place_manual_order
from stonks.production.rules import registered_rules
from stonks.production.rules.settings import RuleSettings, tighter_rule_settings
from stonks.production.rules.tradable_scope import TradableScopeSettings, outside_scope
from tests.fixtures.risk_rules import buy, context, policy, sell
from tests.unit import test_manual_orders as base
from tests.unit.test_manual_orders import NOW, _book, _order

lake, state, owner, portfolio_id, tick = (
    base.lake, base.state, base.owner, base.portfolio_id, base.tick,
)  # fmt: skip

PRICES = {"A.US": 10.0, "V.LSE": 10.0, "BTC-USD.CC": 10.0, "NEW.US": 10.0}
CLASSES = {"A.US": "equity", "V.LSE": "equity", "BTC-USD.CC": "crypto"}


def _apply(orders, scope, positions=None):
    rule = next(r for r in registered_rules() if r.name == "tradable_scope")
    pol = policy(tradable_scope=scope)
    assert rule.enabled(pol)
    book = Portfolio(cash=1e6, positions=positions or {})
    return rule.apply(orders, context(book, PRICES, pol, asset_classes=CLASSES))


def test_off_by_default():
    rule = next(r for r in registered_rules() if r.name == "tradable_scope")
    assert not rule.enabled(policy())


def test_only_the_books_asset_classes_open_and_an_unknown_one_does_not():
    orders = [buy(t, 2.0) for t in PRICES]
    kept, dropped = _apply(orders, {"asset_classes": ["equity"]})
    assert {o.ticker for o in kept} == {"A.US", "V.LSE"}
    reasons = {a.ticker: a.reason for a in dropped}
    assert "is crypto" in reasons["BTC-USD.CC"] and "equity" in reasons["BTC-USD.CC"]
    assert "no known asset class" in reasons["NEW.US"]
    assert {(a.limit, a.observed) for a in dropped} == {(0.0, 2.0)}


def test_only_the_books_markets_open():
    kept, [drop] = _apply([buy("A.US", 1.0), buy("V.LSE", 1.0)], {"markets": ["us"]})
    assert [o.ticker for o in kept] == ["A.US"]
    assert "market LSE" in drop.reason


def test_a_close_outside_the_scope_passes():
    close = [sell("BTC-USD.CC", 2.0)]
    assert _apply(close, {"asset_classes": ["equity"]}, {"BTC-USD.CC": 2.0}) == (close, [])


def test_overrides_only_narrow_it():
    wide = RuleSettings.model_validate({"tradable_scope": {"markets": ["US", "LSE"]}})
    merged = tighter_rule_settings(wide, {"tradable_scope": {"markets": ["LSE", "XETRA"]}})
    assert merged.tradable_scope.markets == ("LSE",)
    nothing = tighter_rule_settings(wide, {"tradable_scope": {"markets": ["XETRA"]}})
    assert nothing.tradable_scope.markets == () and nothing.tradable_scope.active
    assert outside_scope("A.US", CLASSES, nothing.tradable_scope)
    free = tighter_rule_settings(wide, {"tradable_scope": {"asset_classes": ["equity"]}})
    assert free.tradable_scope.markets == ("LSE", "US")


def test_an_unknown_asset_class_never_loads():
    with pytest.raises(ValidationError):
        TradableScopeSettings.model_validate({"asset_classes": ["stamps"]})


def test_the_market_of_an_option_is_its_underlyings():
    assert market_of("AAPL.US:2026-01-16:C:150") == "US" and market_of("VOD.LSE") == "LSE"
    shares = TradableScopeSettings(asset_classes=("equity",))
    assert outside_scope("A.US:2026-01-16:C:150", CLASSES, shares) is None


# ---- a manual order ---------------------------------------------------------------------


def _scoped(portfolio_id, owner, **scope):
    book = _book(portfolio_id, owner)
    return replace(
        book,
        risk=book.risk.model_copy(
            update={"rules": RuleSettings.model_validate({"tradable_scope": scope})}
        ),
    )


def test_a_manual_order_outside_the_scope_is_refused_before_its_price_is_read(
    state, lake, tick, portfolio_id, owner
):
    # NOPE.XX has no price either: the scope answers first, on the ticker
    book = _scoped(portfolio_id, owner, markets=["US"])
    with pytest.raises(ManualOrderRefused, match="market XX") as caught:
        place_manual_order(
            state, lake, _order(portfolio_id, owner, ticker="NOPE.XX"), book, tick,
            now=NOW, preview=True,
        )  # fmt: skip
    assert caught.value.field == "ticker"
    inside = place_manual_order(
        state, lake, _order(portfolio_id, owner), book, tick, now=NOW, preview=True
    )
    assert inside.status == "preview"


def test_a_manual_close_outside_the_scope_passes(state, lake, tick, portfolio_id, owner):
    bought = place_manual_order(
        state, lake, _order(portfolio_id, owner), _book(portfolio_id, owner), tick, now=NOW
    )
    assert bought.status == "filled"
    book = _scoped(portfolio_id, owner, markets=["LSE"])
    sale = _order(portfolio_id, owner, side="sell", quantity=bought.quantity)
    result = place_manual_order(state, lake, sale, book, tick, now=NOW, preview=True)
    assert result.status == "preview"
    with pytest.raises(ManualOrderRefused, match="market US"):
        place_manual_order(
            state, lake, _order(portfolio_id, owner), book, tick, now=NOW, preview=True
        )
