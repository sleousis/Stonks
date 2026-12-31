"""Chart setups as screener metrics (roadmap 23.13): one metric per factor
of the ``setups`` set (:mod:`stonks.factors.library.setups`), valued as the
factor is at the close of the screen date. ``+1`` is a bullish form, ``-1``
a bearish one, ``0`` none, so a screen can ask for ``setup_nr7 >= 1``.

The factor reads the bars known on the date (P12), the same values its
tear sheet and the factor bench test."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from stonks.screener.data import ScreenData
from stonks.screener.metrics.base import ScreenMetric

if TYPE_CHECKING:  # pragma: no cover
    from stonks.factors.base import Factor


class _SetupMetric(ScreenMetric):
    factor_id: ClassVar[str]
    group = "price"
    unit = "ratio"

    @property
    def factor(self) -> Factor:
        from stonks.factors.registry import get_factor

        return get_factor(self.factor_id)

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.values_of(self.factor)


class Engulfing(_SetupMetric):
    id = "setup_engulfing"
    factor_id = "engulfing"
    label = "Engulfing candle"
    description = "+1 bullish engulfing, -1 bearish engulfing, 0 none, on the date."


class Hammer(_SetupMetric):
    id = "setup_hammer"
    factor_id = "hammer"
    label = "Hammer or shooting star"
    description = "+1 hammer after a decline, -1 shooting star after a rise, 0 none."


class Star(_SetupMetric):
    id = "setup_star"
    factor_id = "star"
    label = "Morning or evening star"
    description = "+1 morning star, -1 evening star, 0 none (three candles to the date)."


class InsideBar(_SetupMetric):
    id = "setup_inside_bar"
    factor_id = "inside_bar"
    label = "Inside bar"
    description = "An inside bar on the date, +1 in an uptrend and -1 in a downtrend."


class Nr7(_SetupMetric):
    id = "setup_nr7"
    factor_id = "nr7"
    label = "Narrowest range in 7 days"
    description = (
        "The smallest daily range of the last 7 days: +1 in an uptrend, -1 in a downtrend, 0 none."
    )


class Vcp(_SetupMetric):
    id = "setup_vcp"
    factor_id = "vcp"
    label = "Volatility contraction"
    description = "1 when ranges tighten three times in an uptrend near the 52-week high."


class Squeeze(_SetupMetric):
    id = "setup_squeeze"
    factor_id = "squeeze"
    label = "Tight range breakout setup"
    description = (
        "Prices move in an unusually tight range, a common start of a breakout:"
        " +1 in an uptrend, -1 in a downtrend, 0 none."
    )
