"""A view priced at the flat fallback rate says so (REQ-ADV-OPTPRICE-11)."""

from __future__ import annotations

from datetime import date

from stonks.options.market import PricingMarket, pricing_note
from stonks.options.rates import RateCurveSettings, TreasuryRateCurve

D = date(2026, 3, 2)


def test_no_yields_gives_a_line():
    market = PricingMarket(TreasuryRateCurve({}))
    assert pricing_note(market, D) == (
        "Priced at a flat 0.00% interest rate: no Treasury yields are stored for this day."
    )


def test_stale_yields_give_their_own_line():
    curve = TreasuryRateCurve(
        {0.25: [(date(2026, 1, 2), 4.0)]},
        settings=RateCurveSettings(fallback_rate=0.03),
    )
    note = pricing_note(PricingMarket(curve), D)
    assert note == (
        "Priced at a flat 3.00% interest rate: the stored Treasury yields are more than "
        "10 days old."
    )


def test_fresh_yields_and_flat_markets_say_nothing():
    curve = TreasuryRateCurve({0.25: [(D, 4.0)]})
    assert pricing_note(PricingMarket(curve), D) is None
    assert pricing_note(PricingMarket.flat(0.02), D) is None
    assert pricing_note(None, D) is None
