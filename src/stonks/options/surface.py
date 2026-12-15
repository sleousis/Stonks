"""Volatility surface basics (roadmap 17.2).

A :class:`VolSurface` is built from ``(time, log_moneyness, iv)`` points of
one underlying on one day, where ``log_moneyness = ln(strike / forward)``.

- Within one expiry the smile is linear in log-moneyness between quoted
  strikes and flat beyond the outermost ones.
- Across expiries it interpolates total variance ``iv^2 x time`` linearly
  in time, flat in vol before the first and after the last expiry.

An SVI fit can replace the smile later behind the same class.

:meth:`VolSurface.arbitrage_check` runs the static no-arbitrage checks of
Gatheral and Jacquier (2014) on the quoted slices (REQ-ADV-OPTPRICE-9):

- calendar: total variance does not fall with maturity at any quoted
  log-moneyness of two neighbouring expiries;
- butterfly: within one expiry the undiscounted call price
  ``N(d1) - e^k N(d2)`` (forward 1) is convex in the strike ``e^k``, at the
  quoted strikes and the midpoints between them. A concave stretch is a
  negative risk-neutral density.

It reports the failing slices and never edits the surface.
:func:`surface_from_chain` builds the surface of one day's chain from the
out-of-the-money quotes (puts below the forward, calls at or above it).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np
from scipy.stats import norm

if TYPE_CHECKING:  # pragma: no cover
    from stonks.options.chain import ChainSnapshot, OptionQuote
    from stonks.options.market import PricingMarket

#: Slack of the checks, in total variance and in normalized call price.
ARBITRAGE_TOLERANCE = 1e-6


@dataclass(frozen=True)
class SurfacePoint:
    time: float
    log_moneyness: float
    iv: float


class VolSurface:
    def __init__(self, points: Iterable[SurfacePoint]) -> None:
        by_time: dict[float, list[tuple[float, float]]] = {}
        for p in points:
            if p.time <= 0 or not math.isfinite(p.iv) or p.iv <= 0:
                continue
            by_time.setdefault(p.time, []).append((p.log_moneyness, p.iv))
        if not by_time:
            raise ValueError("a volatility surface needs at least one valid point")
        self._times = sorted(by_time)
        self._smiles: dict[float, tuple[np.ndarray, np.ndarray]] = {}
        for t in self._times:
            pts = sorted(by_time[t])
            self._smiles[t] = (
                np.array([k for k, _ in pts], dtype=float),
                np.array([v for _, v in pts], dtype=float),
            )

    @property
    def times(self) -> list[float]:
        return list(self._times)

    def smile_vol(self, time: float, log_moneyness: float) -> float:
        """The smile of the quoted expiry ``time`` at ``log_moneyness``."""
        ks, vs = self._smiles[time]
        return float(np.interp(log_moneyness, ks, vs))

    def vol(self, time: float, log_moneyness: float = 0.0) -> float:
        """Implied volatility at any ``time`` (years) and log-moneyness."""
        if time <= self._times[0]:
            return self.smile_vol(self._times[0], log_moneyness)
        if time >= self._times[-1]:
            return self.smile_vol(self._times[-1], log_moneyness)
        i = int(np.searchsorted(self._times, time))
        t0, t1 = self._times[i - 1], self._times[i]
        w0 = self.smile_vol(t0, log_moneyness) ** 2 * t0
        w1 = self.smile_vol(t1, log_moneyness) ** 2 * t1
        w = w0 + (w1 - w0) * (time - t0) / (t1 - t0)
        return math.sqrt(max(w, 0.0) / time)

    def atm_term_structure(self) -> list[tuple[float, float]]:
        """``(time, at-the-money vol)`` for every quoted expiry."""
        return [(t, self.smile_vol(t, 0.0)) for t in self._times]

    def total_variance(self, time: float, log_moneyness: float) -> float:
        """``iv^2 x time`` of the quoted expiry ``time``."""
        return self.smile_vol(time, log_moneyness) ** 2 * time

    def arbitrage_check(self, *, tolerance: float = ARBITRAGE_TOLERANCE) -> ArbitrageReport:
        """The static no-arbitrage checks (see the module doc)."""
        calendar: list[CalendarViolation] = []
        for t0, t1 in zip(self._times, self._times[1:], strict=False):
            ks = sorted({*self._smiles[t0][0].tolist(), *self._smiles[t1][0].tolist()})
            for k in ks:
                w0, w1 = self.total_variance(t0, k), self.total_variance(t1, k)
                if w1 < w0 - tolerance:
                    calendar.append(CalendarViolation(t0, t1, k, w0, w1))
        butterfly: list[ButterflyViolation] = []
        for t in self._times:
            quoted = self._smiles[t][0]
            if len(quoted) < 2:
                continue
            mids = (quoted[:-1] + quoted[1:]) / 2
            ks = np.sort(np.concatenate([quoted, mids]))
            strikes = np.exp(ks)
            calls = np.array([_normalized_call(k, self.total_variance(t, k)) for k in ks])
            for i in range(1, len(ks) - 1):
                left = (calls[i] - calls[i - 1]) / (strikes[i] - strikes[i - 1])
                right = (calls[i + 1] - calls[i]) / (strikes[i + 1] - strikes[i])
                convexity = right - left
                if convexity < -tolerance:
                    butterfly.append(ButterflyViolation(t, float(ks[i]), float(convexity)))
        return ArbitrageReport(calendar=calendar, butterfly=butterfly)


def _normalized_call(log_moneyness: float, total_variance: float) -> float:
    """Undiscounted Black call with forward 1 and strike ``e^k``."""
    strike = math.exp(log_moneyness)
    if total_variance <= 0:
        return max(1.0 - strike, 0.0)
    sd = math.sqrt(total_variance)
    d1 = -log_moneyness / sd + sd / 2
    return float(norm.cdf(d1) - strike * norm.cdf(d1 - sd))


@dataclass(frozen=True)
class CalendarViolation:
    """Total variance falls from ``time`` to ``next_time`` at ``log_moneyness``."""

    time: float
    next_time: float
    log_moneyness: float
    variance: float
    next_variance: float


@dataclass(frozen=True)
class ButterflyViolation:
    """The call price is concave in strike at ``log_moneyness`` of ``time``."""

    time: float
    log_moneyness: float
    convexity: float


@dataclass(frozen=True)
class ArbitrageReport:
    calendar: list[CalendarViolation] = field(default_factory=list[CalendarViolation])
    butterfly: list[ButterflyViolation] = field(default_factory=list[ButterflyViolation])

    @property
    def ok(self) -> bool:
        return not self.calendar and not self.butterfly

    @property
    def failing_slices(self) -> list[float]:
        """The expiries (years) that fail a check. A calendar failure is
        charged to the later expiry."""
        times = {c.next_time for c in self.calendar} | {b.time for b in self.butterfly}
        return sorted(times)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "failing_slices": self.failing_slices,
            "calendar": [vars(c) for c in self.calendar],
            "butterfly": [vars(b) for b in self.butterfly],
        }


@dataclass(frozen=True)
class OtmQuoteVol:
    """One out-of-the-money quote's implied vol and where it sits."""

    quote: OptionQuote
    time: float
    log_moneyness: float
    iv: float


def otm_vols(chain: ChainSnapshot, *, market: PricingMarket | None = None) -> list[OtmQuoteVol]:
    """The implied vol of each out-of-the-money quote of ``chain`` (puts
    below the forward, calls at or above it) that has one. Empty without a
    spot."""
    from stonks.options.analytics import analyze
    from stonks.options.market import market_or_flat

    spot = chain.spot
    if spot is None:
        return []
    pricing = market_or_flat(market)
    out: list[OtmQuoteVol] = []
    for quote in chain:
        contract = quote.contract
        time = contract.year_fraction(chain.as_of)
        if time <= 0:
            continue
        inputs = pricing.inputs(contract, chain.as_of, spot=spot, vol=0.2)
        forward = spot * math.exp((inputs.rate - inputs.dividend_yield) * time)
        otm = contract.strike >= forward if contract.right == "call" else contract.strike < forward
        if not otm:
            continue
        iv = analyze(quote, spot, market=pricing).iv
        if iv is None:
            continue
        out.append(OtmQuoteVol(quote, time, math.log(contract.strike / forward), iv))
    return out


def surface_from_chain(
    chain: ChainSnapshot, *, market: PricingMarket | None = None
) -> VolSurface | None:
    """The surface of one day's chain from its out-of-the-money quotes, or
    ``None`` when no quote has an implied vol."""
    points = [SurfacePoint(v.time, v.log_moneyness, v.iv) for v in otm_vols(chain, market=market)]
    return VolSurface(points) if points else None
