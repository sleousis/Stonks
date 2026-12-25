"""Options views behind the console (REQ-ADV-OPTVIEW-5, -6): the payoff
before expiry from the pricing model, the at-the-money term structure, one
expiry's skew and the expected move from the straddle. IV rank and
percentile are tested with the IV history in test_options_data_iv_history.
Synthetic chains, worked against known vols."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.core.options import OptionContract
from stonks.options.chain import ChainSnapshot, OptionQuote
from stonks.options.dividends import DividendRecord, KnownDividendForecast
from stonks.options.market import PricingMarket
from stonks.options.payoff import PayoffLeg, dated_payoff, expiry_payoff, structure_payoff
from stonks.options.rates import TreasuryRateCurve
from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource
from stonks.options.term import expiry_skew, term_structure

DAY = date(2025, 1, 2)


def _chain(spec: SyntheticChainSpec, *, drop_iv: bool = True) -> ChainSnapshot:
    src = SyntheticOptionSource(
        {"X.US": {DAY: 100.0}},
        spec,
        fixed_strikes={"X.US": [float(k) for k in range(70, 135, 5)]},
    )
    quotes = tuple(
        OptionQuote(
            contract=OptionContract(
                r.underlying, r.expiry, r.strike, r.right, r.multiplier, r.style, r.settlement
            ),
            as_of=r.as_of,
            bid=r.bid,
            ask=r.ask,
            last=r.last,
            underlying_price=r.underlying_price,
            # Without the vendor's vol the views solve it from the mark.
            iv=None if drop_iv else r.iv,
        )
        for r in src.fetch_option_quotes("X.US")
    )
    return ChainSnapshot("X.US", DAY, quotes, spot=100.0)


@pytest.fixture
def flat() -> ChainSnapshot:
    return _chain(SyntheticChainSpec(horizon_days=100, style="european"))


# ---- payoff before expiry (OPTVIEW-5) --------------------------------------------------


def _ivs(chain: ChainSnapshot, legs, market: PricingMarket | None = None) -> dict[str, float]:
    from stonks.options.analytics import analyze

    out = {}
    for leg in legs:
        if leg.contract is not None:
            quote = chain.by_id()[leg.contract.contract_id]
            out[leg.contract.contract_id] = analyze(quote, chain.spot, market=market).iv
    return out


def test_the_value_today_starts_near_zero_and_meets_the_expiry_line(flat):
    built = structure_payoff("long_call", flat, {"dte": 45, "delta": 0.5})
    assert built is not None
    legs = built.legs
    expiry = legs[0].contract.expiry
    spots = [s for s, _ in built.payoff.points]
    ivs = _ivs(flat, legs)

    today = dated_payoff(legs, ivs, as_of=DAY, value_date=DAY, spots=spots)
    assert today is not None
    # Priced at the vol its own mark implies, the call is worth what it cost.
    assert dict(today)[100.0] == pytest.approx(0.0, abs=1.0)
    # Before expiry a long call is worth at least its expiry value at every price.
    at_expiry = dict(built.payoff.points)
    assert all(p >= at_expiry[s] - 1e-6 for s, p in today)

    on_expiry = dated_payoff(legs, ivs, as_of=DAY, value_date=expiry, spots=spots)
    assert on_expiry is not None
    for s, p in on_expiry:
        assert p == pytest.approx(at_expiry[s], abs=1e-6)

    halfway = dated_payoff(legs, ivs, as_of=DAY, value_date=DAY + (expiry - DAY) / 2, spots=spots)
    assert halfway is not None
    mid = dict(halfway)[100.0]
    assert at_expiry[100.0] < mid < dict(today)[100.0]


def test_shares_legs_move_one_for_one_before_expiry(flat):
    built = structure_payoff("covered_call", flat, {"dte": 30, "delta": 0.3})
    assert built is not None
    ivs = _ivs(flat, built.legs)
    out = dated_payoff(built.legs, ivs, as_of=DAY, value_date=DAY, spots=[90.0, 100.0, 110.0])
    assert out is not None
    profits = dict(out)
    # The shares gain 1000 from 100 to 110, less what the short call gives back.
    assert 0 < profits[110.0] - profits[100.0] < 1000


def test_a_leg_with_no_vol_draws_no_line():
    contract = OptionContract("X.US", DAY + timedelta(30), 100.0, "call")
    legs = [PayoffLeg(contract, 1, 2.0)]
    assert dated_payoff(legs, {}, as_of=DAY, value_date=DAY, spots=[100.0]) is None
    expiry_payoff(legs, spot=100.0)  # the expiry line still draws


def _treasury(after: float) -> PricingMarket:
    """5 percent yields up to the chain's day, ``after`` percent later."""
    known = [(DAY - timedelta(days=1), 5.0), (DAY, 5.0)]
    later = [(DAY + timedelta(days=d), after) for d in range(1, 60)]
    return PricingMarket(TreasuryRateCurve({0.25: known + later, 1.0: known + later}))


def test_a_value_on_a_later_day_reads_no_yield_published_after_the_chain(flat):
    """P12: a chain in the past valued on a day also in the past holds the
    rates of the chain's day. Later yields must not change it."""
    built = structure_payoff("long_call", flat, {"dte": 45, "delta": 0.5})
    assert built is not None
    later = DAY + timedelta(days=20)

    def value(market: PricingMarket | None):
        ivs = _ivs(flat, built.legs, market)
        return dated_payoff(
            built.legs, ivs, as_of=DAY, value_date=later, spots=[100.0], market=market
        )

    assert value(_treasury(5.0)) == value(_treasury(0.0))
    assert value(_treasury(5.0)) != value(None)  # the chain day's yields do count


def test_a_value_far_after_the_last_yield_keeps_the_known_rate():
    """A chosen day in the future is past every stored yield. The rate of
    the chain's day holds, it does not fall back to the flat rate."""
    market = PricingMarket(TreasuryRateCurve({0.25: [(DAY, 5.0)], 2.0: [(DAY, 5.0)]}))
    contract = OptionContract("X.US", DAY + timedelta(200), 100.0, "call")
    later = DAY + timedelta(days=150)
    held = market.held_inputs(contract, DAY, later, spot=100.0, vol=0.2)
    assert held.time == pytest.approx(50 / 365)
    assert held.rate == pytest.approx(market.rate(contract, DAY)) and held.rate > 0.04


def test_known_cash_dividends_move_closer_and_past_ones_drop_out():
    ex_soon, ex_late = DAY + timedelta(days=10), DAY + timedelta(days=80)
    dividends = KnownDividendForecast(
        {"X.US": [DividendRecord(ex_soon, 1.0, DAY), DividendRecord(ex_late, 1.0, DAY)]}
    )
    market = PricingMarket(dividends=dividends)
    contract = OptionContract("X.US", DAY + timedelta(100), 100.0, "call")
    held = market.held_inputs(contract, DAY, DAY + timedelta(days=30), spot=100.0, vol=0.2)
    assert held.cash_dividends == ((pytest.approx(50 / 365), 1.0),)


# ---- term structure, skew and expected move (OPTVIEW-6) --------------------------------


def test_the_term_structure_reads_the_flat_vol_and_widens_with_time(flat):
    term = term_structure(flat)
    assert len(term) >= 3
    assert [p.expiry for p in term] == sorted(p.expiry for p in term)
    for p in term:
        assert p.days == (p.expiry - DAY).days
        assert p.atm_iv == pytest.approx(0.25, abs=0.01)
        assert p.straddle is not None and p.expected_move == pytest.approx(p.straddle)
        assert p.expected_move_pct == pytest.approx(p.straddle / 100.0)
        assert p.strike == 100.0
    moves = [p.expected_move for p in term]
    assert moves == sorted(moves)
    # An at-the-money straddle is about 0.8 x spot x vol x sqrt(time).
    first = term[0]
    rough = 0.8 * 100.0 * 0.25 * (first.days / 365) ** 0.5
    assert first.expected_move == pytest.approx(rough, rel=0.1)


def test_the_skew_of_a_put_skewed_chain_rises_to_the_left():
    skewed = _chain(SyntheticChainSpec(horizon_days=100, style="european", skew=0.5))
    expiry = skewed.expiries()[1]
    points = expiry_skew(skewed, expiry)
    assert points, "out-of-the-money quotes should give a skew"
    strikes = [p.strike for p in points]
    assert strikes == sorted(strikes)
    low, high = points[0], points[-1]
    assert low.right == "put" and high.right == "call"
    assert low.iv > high.iv + 0.05
    assert low.log_moneyness < 0 < high.log_moneyness


def test_an_expiry_with_no_two_sided_quotes_has_no_straddle():
    contract = OptionContract("X.US", DAY + timedelta(30), 100.0, "call")
    put = OptionContract("X.US", DAY + timedelta(30), 100.0, "put")
    chain = ChainSnapshot(
        "X.US",
        DAY,
        (OptionQuote(contract, DAY, bid=None, ask=2.0), OptionQuote(put, DAY, bid=None, ask=2.0)),
        spot=100.0,
    )
    [point] = term_structure(chain)
    assert point.straddle is None and point.expected_move is None
    assert point.atm_iv is None


def test_no_spot_means_no_term_structure(flat):
    blind = ChainSnapshot("X.US", DAY, flat.quotes, spot=None)
    assert term_structure(blind) == []
    assert expiry_skew(blind, flat.expiries()[0]) == []
