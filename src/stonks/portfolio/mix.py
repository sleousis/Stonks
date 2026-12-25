"""A fixed mix of names, and how money is shared out over names.

:class:`FixedMix` is the target that a person types: a share per name, at
most 100% in all, and the rest is cash. The Fixed mix strategy trades back
to it (``strategies/examples/fixed_mix.py``), and its ``weights`` are what
:func:`stonks.portfolio.contributions.allocate_contribution` spends a plan's
money toward, so both read one target (REQ-LEAD-DRAW-2).

:func:`fill_in` buys a name of the target that is not held yet.
:func:`share_out` turns one amount per name (a company's size, or one over
its volatility) into shares that add up to 1 (REQ-LEAD-DRAW-3).

Pure: no lake, no state.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from stonks.core.types import Portfolio

__all__ = ["MAX_NAMES", "FixedMix", "fill_in", "share_out"]

#: The most names one mix may hold.
MAX_NAMES = 50
#: Typed percentages are rounded, so three thirds may miss 100% by this much.
_ROUNDING = 1e-4

_NAME = r"[A-Za-z0-9][A-Za-z0-9.\-_^=]{0,39}"
_PART = re.compile(rf"\s*({_NAME})\s*[:=]?\s+(\d+(?:\.\d+)?)\s*%\s*(?:[,;]|$|(?=\s))")
_EXAMPLE = "SPY.US 60%, AGG.US 40%"


@dataclass(frozen=True)
class FixedMix:
    """A share of the money per name, as fractions that add up to at most 1."""

    weights: Mapping[str, float]

    def __post_init__(self) -> None:
        if not self.weights:
            raise ValueError("a mix needs at least one name")
        if len(self.weights) > MAX_NAMES:
            raise ValueError(f"a mix holds at most {MAX_NAMES} names")
        out: dict[str, float] = {}
        for raw, weight in self.weights.items():
            name = str(raw).strip().upper()
            if name in out:
                raise ValueError(f"{name} is in the mix twice")
            if not re.fullmatch(_NAME, name):
                raise ValueError(f"{raw!r} is not an instrument id")
            share = _number(weight)
            if share is None or not 0.0 < share <= 1.0:
                raise ValueError(f"the share of {name} must be above 0% and at most 100%")
            out[name] = share
        total = sum(out.values())
        if total > 1.0 + _ROUNDING:
            raise ValueError(f"the shares add up to {total * 100:.6g}%, more than 100%")
        if total > 1.0:  # rounding only: never ask for more money than there is
            out = {name: share / total for name, share in out.items()}
        object.__setattr__(self, "weights", out)

    @classmethod
    def parse(cls, value: Any) -> FixedMix:
        """A mix from text with percent signs (``SPY.US 60%, AGG.US 40%``) or
        from a mapping of name to fraction. The percent sign is required in
        text, so 0.6 is never read as 0.6%."""
        if isinstance(value, FixedMix):
            return value
        if isinstance(value, Mapping):
            return cls(dict(value))
        if not isinstance(value, str):
            raise ValueError(f"a mix is written like {_EXAMPLE}, got {type(value).__name__}")
        weights: dict[str, float] = {}
        at, text = 0, value.strip()
        while at < len(text):
            part = _PART.match(text, at)
            if part is None:
                raise ValueError(
                    f"write each name with its share and a percent sign, such as {_EXAMPLE}"
                )
            name = part.group(1).upper()
            if name in weights:
                raise ValueError(f"{name} is in the mix twice")
            weights[name] = float(part.group(2)) / 100.0
            at = part.end()
        return cls(weights)

    @property
    def cash(self) -> float:
        """The share that stays in cash."""
        return max(0.0, 1.0 - sum(self.weights.values()))

    def text(self) -> str:
        """The mix as :meth:`parse` reads it."""
        return ", ".join(f"{name} {share * 100:.8g}%" for name, share in self.weights.items())

    def drift(self, portfolio: Portfolio, prices: Mapping[str, float]) -> float | None:
        """How far the book is from the mix: the largest gap between a
        name's share of the book and its share here. A name outside the mix
        counts in full. ``None`` when it cannot be told: a held name has no
        price, or the book is worth nothing."""
        held = {t: q for t, q in portfolio.positions.items() if q}
        priced = {t: _number(prices.get(t)) for t in held}
        if any(p is None or p <= 0 for p in priced.values()):
            return None
        value = portfolio.total_value(prices)
        if not (math.isfinite(value) and value > 0):
            return None
        now = {t: q * float(prices[t]) / value for t, q in held.items()}
        return max(abs(now.get(t, 0.0) - self.weights.get(t, 0.0)) for t in {*now, *self.weights})


def fill_in(
    weights: Mapping[str, float], portfolio: Portfolio, prices: Mapping[str, float]
) -> dict[str, float] | None:
    """Targets that buy the names of ``weights`` the book does not hold yet,
    ``None`` when there are none with a price.

    What is held stays as it is while the spare cash covers at least half of
    the missing shares. So a name that got its price late, or that costs more
    than its part in an account of whole shares, does not trim the others day
    after day. With less cash the money sits in the other names, and the whole
    book is traded to ``weights``."""
    value = portfolio.total_value(prices)
    if not (math.isfinite(value) and value > 0):
        return None
    held = {
        t: q * price / value
        for t, q in portfolio.positions.items()
        if q and (price := _price(prices, t)) is not None
    }
    missing = {
        t: w
        for t, w in weights.items()
        if w > 0 and not portfolio.positions.get(t) and _price(prices, t) is not None
    }
    if not missing:
        return None
    if portfolio.cash / value < sum(missing.values()) / 2:
        return dict(weights)
    return {**held, **missing}


def _price(prices: Mapping[str, float], ticker: str) -> float | None:
    price = _number(prices.get(ticker))
    return price if price is not None and price > 0 else None


def share_out(amounts: Mapping[str, float | None]) -> dict[str, float]:
    """Shares that add up to 1, each in proportion to its amount.

    A name whose amount is not known (``None``, not finite, zero or less)
    gets an equal part, and the others share the rest by their amounts. A
    missing figure therefore never drops a name and never hands its money to
    the others unseen."""
    if not amounts:
        return {}
    equal = 1.0 / len(amounts)
    known = {t: a for t, v in amounts.items() if (a := _number(v)) is not None and a > 0}
    if not known:
        return dict.fromkeys(amounts, equal)
    left = equal * len(known)
    top = max(known.values())
    scaled = {t: a / top for t, a in known.items()}  # so huge amounts cannot overflow
    total = sum(scaled.values())
    return {t: left * scaled[t] / total if t in scaled else equal for t in amounts}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None
