"""American pricing with known discrete dividends (REQ-ADV-OPTPRICE-8).

A continuous yield spreads a cash dividend over the whole tenor, so it
cannot see the one moment early exercise pays: just before the ex-date.
With ``cash_dividends`` on the inputs the American models price on a
finite-difference grid that drops the spot by each dividend on its
ex-date, so a call holder can exercise the day before.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date, timedelta

import pytest

from stonks.core.options import OptionContract
from stonks.options.analytics import analyze
from stonks.options.chain import OptionQuote
from stonks.options.dividends import DividendRecord, KnownDividendForecast
from stonks.options.market import PricingMarket
from stonks.options.pricing import PricingInputs, pricing_model
from stonks.options.pricing.quantlib_models import _QuantLibAmerican
from stonks.options.rates import FlatRateCurve

S, K, T, R, VOL = 100.0, 80.0, 1.0, 0.05, 0.2
EX_T, CASH = 0.25, 8.0


def _inputs(right: str = "call", *, with_cash: bool = True) -> PricingInputs:
    pv = CASH * math.exp(-R * EX_T)
    q = -math.log1p(-pv / S) / T
    return PricingInputs(
        right=right,  # type: ignore[arg-type]
        spot=S,
        strike=K,
        time=T,
        rate=R,
        dividend_yield=q,
        vol=VOL,
        cash_dividends=((EX_T, CASH),) if with_cash else (),
    )


@pytest.mark.parametrize("model", ["american_baw", "american_bjerksund", "american_binomial"])
def test_american_call_exercises_just_before_the_ex_date(model):
    # Exercising the moment before the ex-date is worth S - K e^{-r t_ex}
    # today. The American value can never be below it.
    bound = S - K * math.exp(-R * EX_T)
    price = pricing_model(model).price(_inputs())
    assert price >= bound - 0.02


def test_the_yield_approximation_misses_that_exercise():
    # Without the cash dividends the same yield prices below the bound:
    # the reason the row exists.
    bound = S - K * math.exp(-R * EX_T)
    approx = pricing_model("american_baw").price(_inputs(with_cash=False))
    assert approx < bound - 0.2


def test_european_value_is_unchanged_by_the_cash_dividends():
    bs = pricing_model("black_scholes")
    assert bs.price(_inputs()) == pytest.approx(bs.price(_inputs(with_cash=False)))


def test_american_put_with_cash_dividends_is_at_least_the_european():
    bs = pricing_model("black_scholes")
    american = pricing_model("american_baw").price(_inputs("put"))
    assert american >= bs.price(_inputs("put")) - 1e-6


def test_no_cash_dividends_leaves_the_approximations_alone():
    baw = pricing_model("american_baw")
    plain = _inputs(with_cash=False)
    assert baw.price(plain) == pytest.approx(baw.price(plain.with_vol(VOL)))


def test_greeks_age_the_dividends_with_the_option():
    g = pricing_model("american_baw").greeks(_inputs())
    assert 0.0 < g.delta <= 1.0
    assert math.isfinite(g.theta)


def test_aged_drops_dividends_already_ex():
    aged = _inputs().aged(0.3)
    assert aged.cash_dividends == ()
    assert aged.time == pytest.approx(0.7)
    kept = _inputs().aged(0.1)
    assert kept.cash_dividends[0][0] == pytest.approx(0.15)


@pytest.mark.parametrize("when", [0.0, 1.5, math.nan])
def test_inputs_reject_a_dividend_outside_the_tenor(when):
    with pytest.raises(ValueError):
        PricingInputs("call", S, K, T, cash_dividends=((when, 1.0),))


def test_market_passes_known_dividends_as_cash():
    as_of = date(2025, 3, 3)
    ex = as_of + timedelta(days=91)
    forecast = KnownDividendForecast(
        {"AAPL.US": [DividendRecord(ex, CASH, as_of - timedelta(days=5))]}, trailing_days=0
    )
    market = PricingMarket(FlatRateCurve(R), forecast)
    contract = OptionContract("AAPL.US", as_of + timedelta(days=365), K, "call")
    inputs = market.inputs(contract, as_of, spot=S, vol=VOL)
    assert inputs.cash_dividends == ((pytest.approx(91 / 365), CASH),)
    assert inputs.cash_dividend_yield() == pytest.approx(inputs.dividend_yield, rel=1e-3)
    # an undeclared dividend is not known (P12)
    blind = KnownDividendForecast({"AAPL.US": [DividendRecord(ex, CASH, None)]}, trailing_days=0)
    assert (
        PricingMarket(FlatRateCurve(R), blind)
        .inputs(contract, as_of, spot=S, vol=VOL)
        .cash_dividends
        == ()
    )


def test_greeks_hold_the_cash_dividends_while_bumping():
    """A bump must not turn part of the cash dividends into a yield: that
    put a kink at today's spot and cost almost half of the gamma."""
    model = pricing_model("american_baw")
    base = PricingInputs(
        right="call",
        spot=100.0,
        strike=100.0,
        time=0.5,
        rate=0.04,
        vol=0.25,
        cash_dividends=((0.1, 1.0), (0.35, 1.0)),
    )

    def at(**changes):
        moved = replace(base, **changes)
        return model.price(replace(moved, dividend_yield=moved.cash_dividend_yield()))

    up, mid, down = at(spot=102.0), at(), at(spot=98.0)
    g = model.greeks(replace(base, dividend_yield=base.cash_dividend_yield()))
    assert g.gamma == pytest.approx((up - 2 * mid + down) / 4.0, rel=0.05)
    assert g.delta == pytest.approx((up - down) / 4.0, abs=0.003)
    later = tuple((t - 1 / 365, a) for t, a in base.cash_dividends)
    aged = at(time=0.5 - 1 / 365, cash_dividends=later)
    assert g.theta == pytest.approx((aged - mid) * 365, rel=0.02)


def test_moved_keeps_the_yield_beyond_the_cash_dividends():
    base = _inputs()
    extra = replace(base, dividend_yield=base.cash_dividend_yield() + 0.01)
    moved = extra.moved(spot=extra.spot * 1.1)
    assert moved.dividend_yield - moved.cash_dividend_yield() == pytest.approx(0.01)
    plain = replace(base, cash_dividends=(), dividend_yield=0.02)
    assert plain.moved(spot=50.0) == replace(plain, spot=50.0)


# ---- how many prices one quote takes (each is a full grid) ------------------------------


@pytest.fixture
def grid_prices(monkeypatch):
    """Counts the finite-difference prices the American models make."""
    count = [0]
    real = _QuantLibAmerican.price

    def price(self, inputs):
        count[0] += bool(inputs.cash_dividends)
        return real(self, inputs)

    monkeypatch.setattr(_QuantLibAmerican, "price", price)
    return count


CASES = [
    (right, strike, vol)
    for right in ("call", "put")
    for strike in (85.0, 100.0, 115.0)
    for vol in (0.15, 0.3, 0.9)
]


def _case(right: str, strike: float, vol: float) -> PricingInputs:
    pv = 0.6 * math.exp(-0.04 * 0.08)
    return PricingInputs(
        right=right,  # type: ignore[arg-type]
        spot=100.0,
        strike=strike,
        time=0.25,
        rate=0.04,
        dividend_yield=-math.log1p(-pv / 100.0) / 0.25,
        vol=vol,
        cash_dividends=((0.08, 0.6),),
    )


@pytest.mark.parametrize(("right", "strike", "vol"), CASES)
def test_implied_vol_with_a_dividend_takes_few_prices(grid_prices, right, strike, vol):
    baw = pricing_model("american_baw")
    inputs = _case(right, strike, vol)
    price = baw.price(inputs)
    grid_prices[0] = 0
    solved = baw.implied_vol(inputs.with_vol(0.2), price)
    assert solved == pytest.approx(vol, abs=1e-5)
    # far in the money a price hardly moves with the vol, so the search takes longer
    assert grid_prices[0] <= (8 if price - inputs.intrinsic < 0.5 else 4)


def test_implied_vol_with_a_dividend_is_none_outside_the_bounds():
    baw = pricing_model("american_baw")
    call, put = _case("call", 85.0, 0.2), _case("put", 115.0, 0.2)
    assert baw.implied_vol(call, call.intrinsic - 0.5) is None
    assert baw.implied_vol(call, 0.0) is None
    assert baw.implied_vol(call, 100.5) is None
    assert baw.implied_vol(put, put.intrinsic - 0.5) is None


def test_the_delta_alone_is_the_delta_of_the_greeks(grid_prices):
    baw = pricing_model("american_baw")
    inputs = _case("put", 100.0, 0.3)
    want = baw.greeks(inputs).delta
    grid_prices[0] = 0
    assert baw.delta(inputs) == want
    assert grid_prices[0] <= 2


def test_a_mark_and_a_vol_need_no_greeks(grid_prices):
    as_of = date(2025, 6, 2)
    contract = OptionContract("X.US", as_of + timedelta(days=45), 100.0, "call")
    forecast = KnownDividendForecast(
        {"X.US": [DividendRecord(as_of + timedelta(days=20), 0.5, as_of)]}, trailing_days=0
    )
    market = PricingMarket(FlatRateCurve(0.04), forecast)
    quote = OptionQuote(contract, as_of, bid=4.0, ask=4.2, iv=0.3)
    light = analyze(quote, 100.0, market=market, with_greeks=False)
    assert (light.iv, light.mark, light.greeks) == (0.3, pytest.approx(4.1), None)
    assert grid_prices[0] == 0
    assert analyze(quote, 100.0, market=market).greeks is not None
