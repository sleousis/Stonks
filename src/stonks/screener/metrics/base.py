"""The screen metric seam.

A :class:`ScreenMetric` turns what the lake knew on a date into one number
per ticker, for example a trailing return or a P/E ratio. Metrics read
through :class:`~stonks.screener.data.ScreenData`, which loads each kind
of input once per screen and only what was known on the date (P12).

Adding a metric is one new class in a :mod:`stonks.screener.metrics`
module; the registry (:mod:`stonks.screener.registry`) finds it. With a
``direction`` and a ``hypothesis`` it is a factor too, so it can be ranked,
tested and traded (REQ-LEAD-RANK-2).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, ClassVar, Literal

if TYPE_CHECKING:  # pragma: no cover
    from stonks.factors.base import Factor
    from stonks.screener.data import ScreenData

MetricGroup = Literal["price", "fundamental", "calendar"]
#: How a value reads: a plain ratio, a fraction shown as a percent, or a
#: money amount in the instrument's currency, or whole calendar days.
MetricUnit = Literal["ratio", "percent", "money", "days"]


class ScreenMetric(ABC):
    """One screenable number per ticker. A ticker with no value (no data,
    a loss for P/E, a stale price) is left out of the result."""

    id: ClassVar[str]
    label: ClassVar[str]
    group: ClassVar[MetricGroup]
    unit: ClassVar[MetricUnit]
    description: ClassVar[str]
    #: ``+1`` when higher values should earn more, ``-1`` when lower should.
    direction: ClassVar[int] = 1
    #: Why it should rank returns and when it fails (P1). A metric that says
    #: so is also a factor (:mod:`stonks.factors.library.screen`).
    hypothesis: ClassVar[str] = ""

    @property
    def factor(self) -> Factor | None:
        """The library factor the metric reads, when it is one."""
        return None

    @abstractmethod
    def compute(self, data: ScreenData) -> dict[str, float]:
        """Values by ticker, for the tickers of ``data`` that have one."""
