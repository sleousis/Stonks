"""Crypto perpetual futures are not offered for paper or live trading
(REQ-LEAD-COIN-23, LEAD18): every opening order for a coin derivative is
dropped by a rule no setting turns off, and a crypto instrument can only be
spot."""

from __future__ import annotations

import pytest

from stonks.core.instruments import InstrumentSpec, is_crypto_derivative
from stonks.core.types import Order, Portfolio
from stonks.production.rules import registered_rules
from stonks.production.rules.crypto_spot_only import SPOT_ONLY_REASON, CryptoSpotOnly
from stonks.production.rules.settings import RuleSettings


@pytest.mark.parametrize(
    "ticker",
    [
        "BTC/USDT:USDT",  # CCXT's linear perpetual
        "BTC/USD:BTC",  # CCXT's inverse perpetual
        "ETH/USD:USD-261225",  # CCXT's dated future
        "BTC-PERP",
        "BTC-USD-SWAP",
        "PF_XBTUSD",  # Kraken Futures' perpetual
        "XBT-PERP.CC",
        "PERP-PERP",  # the perpetual of a coin that is itself called PERP
        "FI_XBTUSD_261225",  # Kraken Futures' dated future
        "BTC-USD-261225",
        "BTC-25DEC26",
    ],
)
def test_coin_derivatives_are_known(ticker):
    assert is_crypto_derivative(ticker)


@pytest.mark.parametrize(
    ("ticker", "asset_class"),
    [
        ("BTC-USD.CC", "crypto"),
        ("BTC-EUR", "crypto"),
        ("BTC/EUR", "crypto"),  # a CCXT spot pair
        ("PI-USD.CC", "crypto"),  # spot coins whose own name looks like one
        ("PERP-USD.CC", "crypto"),
        ("SWAP-USD.CC", None),
        ("SWAP/USD", "crypto"),
        ("AAPL.US", "equity"),
        ("SWAP.US", "equity"),  # a stock may be named anything
        ("PI.US", None),  # ... and a class the lake does not know is not a coin
        ("AAPL.US:2026-01-16:C:150", "equity"),  # an option is not a coin
    ],
)
def test_spot_coins_and_other_assets_are_not(ticker, asset_class):
    assert not is_crypto_derivative(ticker, asset_class)


def test_a_crypto_instrument_can_only_be_spot():
    InstrumentSpec(symbol="BTC-USD.CC", asset_class="crypto")
    with pytest.raises(ValueError, match="spot"):
        InstrumentSpec(symbol="BTC-PERP", asset_class="crypto", kind="future", underlying="BTC")


def _ctx(classes):
    from stonks.production.rules import RiskContext

    return RiskContext(
        portfolio=Portfolio(cash=10_000.0, positions={}),
        prices={"BTC/USDT:USDT": 50_000.0, "BTC-USD.CC": 50_000.0},
        asset_classes=classes,
        policy=_Policy(),
    )


class _Policy:
    rules = RuleSettings()


def _buy(ticker: str) -> Order:
    return Order(client_id=f"c:{ticker}", ticker=ticker, side="buy", quantity=0.01)


def test_the_rule_is_always_on_and_registered():
    rule = next(r for r in registered_rules() if r.name == "crypto_spot_only")
    assert isinstance(rule, CryptoSpotOnly)
    assert rule.enabled(None) and rule.enabled(_Policy())
    assert "crypto_spot_only" not in RuleSettings.model_fields  # nothing to turn off


def test_an_order_for_a_perpetual_is_dropped_and_spot_goes_through():
    rule = CryptoSpotOnly()
    classes = {"BTC/USDT:USDT": "crypto", "BTC-USD.CC": "crypto"}
    kept, adjustments = rule.apply([_buy("BTC/USDT:USDT"), _buy("BTC-USD.CC")], _ctx(classes))
    assert [o.ticker for o in kept] == ["BTC-USD.CC"]
    [adj] = adjustments
    assert adj.ticker == "BTC/USDT:USDT" and adj.rule == "crypto_spot_only"
    assert adj.adjusted_quantity == 0.0 and adj.reason == SPOT_ONLY_REASON
