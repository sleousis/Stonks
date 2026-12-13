"""Static no-arbitrage checks of a volatility surface (REQ-ADV-OPTPRICE-9).

Two checks, after Gatheral and Jacquier (2014, arXiv:1204.0646):

- calendar: total variance ``iv^2 x time`` never falls with maturity at a
  fixed log-moneyness;
- butterfly: the undiscounted call price is convex in strike (no negative
  density) within each expiry's smile.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.core.options import OptionContract
from stonks.options.chain import ChainSnapshot, OptionQuote
from stonks.options.pricing import pricing_model
from stonks.options.surface import SurfacePoint, VolSurface, surface_from_chain

KS = (-0.2, -0.1, 0.0, 0.1, 0.2)


def _surface(smiles: dict[float, list[float]]) -> VolSurface:
    return VolSurface(
        SurfacePoint(t, k, v) for t, vols in smiles.items() for k, v in zip(KS, vols, strict=True)
    )


def test_a_clean_smile_surface_passes():
    report = _surface(
        {0.25: [0.26, 0.23, 0.21, 0.20, 0.205], 1.0: [0.25, 0.23, 0.215, 0.205, 0.205]}
    ).arbitrage_check()
    assert report.ok
    assert report.failing_slices == []


def test_falling_total_variance_is_a_calendar_failure():
    # 1y at 10% vol has less total variance than 3m at 30%.
    report = _surface({0.25: [0.30] * 5, 1.0: [0.10] * 5}).arbitrage_check()
    assert not report.ok
    assert {(c.time, c.next_time) for c in report.calendar} == {(0.25, 1.0)}
    assert report.failing_slices == [1.0]


def test_a_spiked_smile_is_a_butterfly_failure():
    # One strike far above its neighbours makes the call price concave there.
    report = _surface({0.5: [0.20, 0.20, 0.80, 0.20, 0.20]}).arbitrage_check()
    assert not report.ok
    assert report.butterfly
    assert all(b.time == 0.5 for b in report.butterfly)
    assert report.failing_slices == [0.5]
    assert report.as_dict()["ok"] is False


def test_surface_from_chain_uses_out_of_the_money_quotes():
    as_of = date(2025, 3, 3)
    expiry = as_of + timedelta(days=91)
    bs = pricing_model("black_scholes")
    quotes = []
    for strike in (90.0, 100.0, 110.0):
        for right in ("call", "put"):
            c = OptionContract("XYZ.US", expiry, strike, right, style="european")
            from stonks.options.pricing import PricingInputs

            px = bs.price(PricingInputs(right, 100.0, strike, c.year_fraction(as_of), vol=0.25))
            quotes.append(
                OptionQuote(
                    contract=c, as_of=as_of, bid=px * 0.99, ask=px * 1.01, underlying_price=100.0
                )
            )
    snap = ChainSnapshot("XYZ.US", as_of, tuple(quotes), spot=100.0)
    surface = surface_from_chain(snap)
    assert surface is not None
    assert surface.vol(surface.times[0], 0.0) == pytest.approx(0.25, abs=0.01)
    assert surface.arbitrage_check().ok


def test_surface_from_an_empty_chain_is_none():
    assert surface_from_chain(ChainSnapshot("XYZ.US", date(2025, 3, 3), (), spot=100.0)) is None
