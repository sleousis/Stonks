"""Term structure, skew and expected move of one day's chain
(REQ-ADV-OPTVIEW-6, docs/design/options.md s7 stage 1).

- :func:`term_structure`: for each listed expiry, the at-the-money implied
  vol read off the chain's surface (:func:`~stonks.options.surface.surface_from_chain`
  at log-moneyness 0), and the expected move to that expiry from the
  straddle: the call and put mids at the strike nearest the spot. The
  straddle price is the move the market prices in, in money per share, and
  is shown as such, a rough one standard deviation band, not a forecast.
- :func:`expiry_skew`: the implied vol of each out-of-the-money quote of one
  expiry by strike, puts below the forward and calls above it.

Research only: nothing here trades.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from stonks.options.chain import ChainSnapshot
from stonks.options.market import PricingMarket
from stonks.options.surface import otm_vols, surface_from_chain


@dataclass(frozen=True)
class TermPoint:
    expiry: date
    days: int
    #: The at-the-money implied vol, ``None`` when the expiry has none.
    atm_iv: float | None
    #: The strike the straddle is priced at (nearest the spot).
    strike: float | None
    #: Call mid plus put mid at ``strike``, per share.
    straddle: float | None
    #: The straddle price: the move to expiry the market prices in.
    expected_move: float | None
    #: ``expected_move`` over the spot.
    expected_move_pct: float | None


@dataclass(frozen=True)
class SkewPoint:
    strike: float
    log_moneyness: float
    iv: float
    right: Literal["call", "put"]


def _straddle(chain: ChainSnapshot, expiry: date, spot: float) -> tuple[float, float] | None:
    """``(strike, call mid + put mid)`` at the strike nearest ``spot`` that
    has a two-sided call and put."""
    calls: dict[float, float] = {}
    puts: dict[float, float] = {}
    for quote in chain.filter(expiry=expiry, two_sided=True):
        mid = quote.mid
        if mid is None:  # pragma: no cover - two_sided gives a mid
            continue
        side = calls if quote.contract.right == "call" else puts
        side[quote.contract.strike] = mid
    both = sorted(set(calls) & set(puts), key=lambda k: (abs(k - spot), k))
    if not both:
        return None
    strike = both[0]
    return strike, calls[strike] + puts[strike]


def term_structure(chain: ChainSnapshot, *, market: PricingMarket | None = None) -> list[TermPoint]:
    """One point per expiry after the chain's day; empty without a spot."""
    spot = chain.spot
    if spot is None or spot <= 0:
        return []
    surface = surface_from_chain(chain, market=market)
    quoted = set(surface.times) if surface is not None else set()
    points: list[TermPoint] = []
    for expiry in chain.expiries():
        days = (expiry - chain.as_of).days
        if days <= 0:
            continue
        time = days / 365.0
        atm = surface.smile_vol(time, 0.0) if surface is not None and time in quoted else None
        found = _straddle(chain, expiry, spot)
        strike, straddle = found if found is not None else (None, None)
        points.append(
            TermPoint(
                expiry=expiry,
                days=days,
                atm_iv=atm,
                strike=strike,
                straddle=straddle,
                expected_move=straddle,
                expected_move_pct=None if straddle is None else straddle / spot,
            )
        )
    return points


def expiry_skew(
    chain: ChainSnapshot, expiry: date, *, market: PricingMarket | None = None
) -> list[SkewPoint]:
    """The out-of-the-money implied vols of ``expiry`` by strike."""
    one = ChainSnapshot(
        chain.underlying, chain.as_of, tuple(chain.filter(expiry=expiry)), chain.spot
    )
    points = [
        SkewPoint(v.quote.contract.strike, v.log_moneyness, v.iv, v.quote.contract.right)
        for v in otm_vols(one, market=market)
    ]
    return sorted(points, key=lambda p: p.strike)
