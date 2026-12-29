"""The option pricing seam (roadmap 17.2).

A :class:`PricingModel` prices one vanilla option from plain numbers
(:class:`PricingInputs`), returns its Greeks and solves its implied
volatility. Library types (QuantLib) never leave the model modules:
callers pass our inputs and get floats and :class:`Greeks` back.

Models register with ``@register_pricing_model`` and are found by name
(:func:`pricing_model`). Every module in this package is imported on the
first lookup, so a new model is one new file.

Units
-----
- ``time`` is in years (Actual/365 calendar time).
- ``rate`` and ``dividend_yield`` are continuously compounded, per year.
- ``cash_dividends`` are the known discrete dividends before expiry as
  ``(time to the ex-date in years, cash per share)``. Their present value
  is already inside ``dividend_yield`` (the escrowed yield), so a model
  that ignores them still prices the right European value. The American
  models use them to model the early exercise just before an ex-date
  (REQ-ADV-OPTPRICE-8).
- ``vol`` is a decimal (0.20 is 20%).
- :class:`Greeks` are per share of the underlying: ``vega`` per 1.00 of
  vol (divide by 100 for one vol point, :attr:`Greeks.vega_per_point`),
  ``theta`` per year (:attr:`Greeks.theta_per_day` per calendar day) and
  ``rho`` per 1.00 of rate.

Implied volatility that cannot be solved (a price outside the no-arbitrage
bounds, a stale quote) is ``None``, never a guess.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, ClassVar, Literal

from stonks.core.discovery import import_once, register_into
from stonks.core.options import OptionContract, OptionRight

ModelStyle = Literal["european", "american"]

#: Implied volatility search bracket.
MIN_VOL = 1e-4
MAX_VOL = 5.0
#: Price tolerance of the implied-volatility solve.
IV_TOLERANCE = 1e-8

#: :func:`solve_implied_vol_near` stops when a step moves the vol by less.
#: A step this small leaves an error far below it, and both are far below
#: what one cent of price is worth in vol.
NEAR_VOL_STEP = 1e-4
_NEAR_VOL_STEPS = 8

#: Bumps of the finite-difference Greeks.
_SPOT_BUMP = 0.01  # relative
_VOL_BUMP = 1e-3
_RATE_BUMP = 1e-4
_TIME_BUMP = 1.0 / 365.0


@dataclass(frozen=True)
class PricingInputs:
    """One vanilla option in plain numbers."""

    right: OptionRight
    spot: float
    strike: float
    time: float
    rate: float = 0.0
    dividend_yield: float = 0.0
    vol: float = 0.2
    cash_dividends: tuple[tuple[float, float], ...] = ()

    def __post_init__(self) -> None:
        if self.right not in ("call", "put"):
            raise ValueError(f"right must be call or put, got {self.right!r}")
        for name in ("spot", "strike"):
            value = getattr(self, name)
            if not (math.isfinite(value) and value > 0):
                raise ValueError(f"{name} must be positive, got {value}")
        if not (math.isfinite(self.time) and self.time >= 0):
            raise ValueError(f"time must be non-negative, got {self.time}")
        if not (math.isfinite(self.vol) and self.vol >= 0):
            raise ValueError(f"vol must be non-negative, got {self.vol}")
        if not (math.isfinite(self.rate) and math.isfinite(self.dividend_yield)):
            raise ValueError("rate and dividend_yield must be finite")
        for when, amount in self.cash_dividends:
            if not (math.isfinite(when) and 0 < when <= self.time):
                raise ValueError(f"a cash dividend must go ex inside (0, time], got {when}")
            if not (math.isfinite(amount) and amount >= 0):
                raise ValueError(f"a cash dividend must be non-negative, got {amount}")

    def cash_dividend_yield(self) -> float:
        """The part of ``dividend_yield`` the cash dividends stand for: the
        ``q`` with ``S exp(-q T) = S - PV(cash dividends)``."""
        if not self.cash_dividends or self.time <= 0:
            return 0.0
        pv = sum(a * math.exp(-self.rate * t) for t, a in self.cash_dividends)
        pv = min(pv, self.spot * 0.999)
        return -math.log1p(-pv / self.spot) / self.time

    @property
    def intrinsic(self) -> float:
        if self.right == "call":
            return max(self.spot - self.strike, 0.0)
        return max(self.strike - self.spot, 0.0)

    def with_vol(self, vol: float) -> PricingInputs:
        return replace(self, vol=vol)

    def aged(self, years: float) -> PricingInputs:
        """The same option ``years`` later: less time, and the cash
        dividends that went ex in between dropped."""
        time = max(self.time - years, 0.0)
        kept = tuple((t - years, a) for t, a in self.cash_dividends if t - years > 0)
        return self.moved(time=time, cash_dividends=kept)

    def moved(self, **changes: Any) -> PricingInputs:
        """The inputs with ``changes``, holding the cash dividends and the
        yield beyond them. ``dividend_yield`` stands for the cash dividends
        at one spot, rate and time, so a plain ``replace`` of one of those
        would turn part of the cash into a continuous yield."""
        moved = replace(self, **changes)
        if not self.cash_dividends:
            return moved
        beyond = self.dividend_yield - self.cash_dividend_yield()
        return replace(moved, dividend_yield=beyond + moved.cash_dividend_yield())


@dataclass(frozen=True)
class Greeks:
    """Per share of the underlying; see the module doc for units."""

    delta: float
    gamma: float
    vega: float
    theta: float
    rho: float

    @property
    def vega_per_point(self) -> float:
        return self.vega / 100.0

    @property
    def theta_per_day(self) -> float:
        return self.theta / 365.0

    def scaled(self, factor: float) -> Greeks:
        """Every Greek times ``factor`` (quantity x multiplier for a position)."""
        return Greeks(
            delta=self.delta * factor,
            gamma=self.gamma * factor,
            vega=self.vega * factor,
            theta=self.theta * factor,
            rho=self.rho * factor,
        )

    def __add__(self, other: Greeks) -> Greeks:
        return Greeks(
            delta=self.delta + other.delta,
            gamma=self.gamma + other.gamma,
            vega=self.vega + other.vega,
            theta=self.theta + other.theta,
            rho=self.rho + other.rho,
        )


ZERO_GREEKS = Greeks(0.0, 0.0, 0.0, 0.0, 0.0)


def inputs_for(
    contract: OptionContract,
    as_of: date,
    *,
    spot: float,
    vol: float,
    rate: float = 0.0,
    dividend_yield: float = 0.0,
) -> PricingInputs:
    """The pricing inputs of ``contract`` on ``as_of``."""
    return PricingInputs(
        right=contract.right,
        spot=spot,
        strike=contract.strike,
        time=contract.year_fraction(as_of),
        rate=rate,
        dividend_yield=dividend_yield,
        vol=vol,
    )


class PricingModel(ABC):
    """Prices, Greeks and implied volatility of vanilla options."""

    name: ClassVar[str]
    style: ClassVar[ModelStyle]

    @abstractmethod
    def price(self, inputs: PricingInputs) -> float:
        """The option value per share."""

    def greeks(self, inputs: PricingInputs) -> Greeks:
        """Finite-difference Greeks (central in spot, vol and rate, one
        calendar day forward in time). Models with analytic Greeks
        override this."""
        return finite_difference_greeks(self.price, inputs)

    def delta(self, inputs: PricingInputs) -> float:
        """The delta of :meth:`greeks` alone. A model that prices slowly
        overrides it to skip the other Greeks."""
        return self.greeks(inputs).delta

    def implied_vol(self, inputs: PricingInputs, price: float) -> float | None:
        """The vol at which :meth:`price` equals ``price``, or ``None`` when
        no vol in ``[MIN_VOL, MAX_VOL]`` does."""
        return solve_implied_vol(self.price, inputs, price)


def finite_difference_delta(
    price_fn: Callable[[PricingInputs], float], inputs: PricingInputs
) -> float:
    """The delta of :func:`finite_difference_greeks`, two prices instead of eight."""
    ds = inputs.spot * _SPOT_BUMP
    up = price_fn(inputs.moved(spot=inputs.spot + ds))
    down = price_fn(inputs.moved(spot=inputs.spot - ds))
    return (up - down) / (2 * ds)


def finite_difference_greeks(
    price_fn: Callable[[PricingInputs], float], inputs: PricingInputs
) -> Greeks:
    ds = inputs.spot * _SPOT_BUMP
    up = price_fn(inputs.moved(spot=inputs.spot + ds))
    mid = price_fn(inputs)
    down = price_fn(inputs.moved(spot=inputs.spot - ds))
    delta = (up - down) / (2 * ds)
    gamma = (up - 2 * mid + down) / (ds * ds)
    dv = min(_VOL_BUMP, inputs.vol) if inputs.vol > 0 else _VOL_BUMP
    vega = (
        price_fn(replace(inputs, vol=inputs.vol + dv))
        - price_fn(replace(inputs, vol=max(inputs.vol - dv, 0.0)))
    ) / (inputs.vol + dv - max(inputs.vol - dv, 0.0))
    rho = (
        price_fn(inputs.moved(rate=inputs.rate + _RATE_BUMP))
        - price_fn(inputs.moved(rate=inputs.rate - _RATE_BUMP))
    ) / (2 * _RATE_BUMP)
    if inputs.time > _TIME_BUMP:
        theta = (price_fn(inputs.aged(_TIME_BUMP)) - mid) / _TIME_BUMP
    else:
        theta = (inputs.intrinsic - mid) / max(inputs.time, _TIME_BUMP)
    return Greeks(delta=delta, gamma=gamma, vega=vega, theta=theta, rho=rho)


def solve_implied_vol(
    price_fn: Callable[[PricingInputs], float], inputs: PricingInputs, price: float
) -> float | None:
    """Bracketed root solve (Brent) of ``price_fn(vol) = price``."""
    if not math.isfinite(price) or price <= 0 or inputs.time <= 0:
        return None
    lo, hi = inputs.with_vol(MIN_VOL), inputs.with_vol(MAX_VOL)
    f_lo = price_fn(lo) - price
    f_hi = price_fn(hi) - price
    if abs(f_lo) <= IV_TOLERANCE:
        return MIN_VOL
    if f_lo > 0 or f_hi < 0:
        return None
    from scipy.optimize import brentq  # here, not at import: scipy is slow to load

    root: Any = brentq(lambda v: price_fn(inputs.with_vol(v)) - price, MIN_VOL, MAX_VOL, xtol=1e-10)
    return float(root)


def solve_implied_vol_near(
    price_fn: Callable[[PricingInputs], float],
    inputs: PricingInputs,
    price: float,
    *,
    start: float,
    vega: float,
) -> float | None:
    """Secant steps to ``price_fn(vol) = price`` from a close guess
    ``start`` whose price moves by about ``vega`` per 1.00 of vol. Takes two
    or three prices where the bracketed solve takes a dozen. ``None`` when
    it does not settle: the caller then runs :func:`solve_implied_vol`."""
    vol, slope = start, vega
    miss = price_fn(inputs.with_vol(vol)) - price
    for _ in range(_NEAR_VOL_STEPS):
        if not slope > 0:
            return None
        # far in the money the first slope can be much too flat: never more
        # than halve or double the vol in one step
        step = min(max(-miss / slope, -vol / 2), vol)
        if not MIN_VOL < vol + step < MAX_VOL:
            return None
        if abs(step) <= NEAR_VOL_STEP:
            return vol + step
        next_miss = price_fn(inputs.with_vol(vol + step)) - price
        vol, slope, miss = vol + step, (next_miss - miss) / step, next_miss
    return None


# ---- registry -----------------------------------------------------------------

_MODELS: dict[str, type[PricingModel]] = {}


def register_pricing_model(cls: type[PricingModel]) -> type[PricingModel]:
    """Class decorator adding a model to the registry. Names are unique."""
    return register_into(_MODELS, cls.name, cls, what="pricing model")


def _discover() -> None:
    import_once("stonks.options.pricing")


def pricing_models() -> dict[str, type[PricingModel]]:
    """Every registered model by name, sorted."""
    _discover()
    return dict(sorted(_MODELS.items()))


def pricing_model(name: str) -> PricingModel:
    """A fresh instance of the model called ``name``."""
    models = pricing_models()
    if name not in models:
        raise ValueError(f"unknown pricing model {name!r}; choose one of {sorted(models)}")
    return models[name]()


def default_model_for(contract: OptionContract) -> PricingModel:
    """Black-Scholes for European contracts, the Barone-Adesi-Whaley
    approximation for American ones."""
    return pricing_model("black_scholes" if contract.style == "european" else "american_baw")
