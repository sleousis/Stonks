"""Did one name rise more than another? A question about the whole market.

``rose_more`` compares the total return of two names over the same number of
bars. The usual pair is a bond fund against a cash fund: while bonds beat
cash, money is calm and stocks tend to do well (Antonacci's absolute
momentum, and the risk on, risk off example of Composer's editor tutorial).
Like every condition it answers the risk-off question, so it triggers when
``ticker`` did not rise more than ``than_ticker``. A tie is not a rise.

Registered with the condition registry just by living in a
``features/regime_*.py`` module.
"""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import Field

from stonks.core.interval import Interval
from stonks.features.regime_conditions import ConditionContext, RegimeCondition, _closes

__all__ = ["RoseMoreCondition"]


class RoseMoreCondition(RegimeCondition):
    """``ticker`` did not rise more than ``than_ticker`` over ``days`` bars."""

    kind: ClassVar[str] = "rose_more"

    ticker: str = "BND.US"
    than_ticker: str = "BIL.US"
    days: int = Field(default=60, ge=2, le=1000)
    interval: str = "1d"

    def history_bars(self) -> int:
        return Interval.parse(self.interval).daily_bars(self.days)

    def calm_words(self) -> str:
        unit = "days" if self.interval == "1d" else f"bars ({self.interval})"
        return f"{self.ticker} rose more than {self.than_ticker} over {self.days} {unit}"

    def _rise(self, ticker: str, as_of: Any, ctx: ConditionContext) -> float | None:
        closes = _closes(ctx, ticker, self.interval, as_of, self.days + 1).to_numpy()
        if len(closes) <= self.days or not closes[0] > 0:
            return None
        return float(closes[-1] / closes[0] - 1.0)

    def triggered(self, as_of: Any, ctx: ConditionContext) -> bool | None:
        mine = self._rise(self.ticker, as_of, ctx)
        other = self._rise(self.than_ticker, as_of, ctx)
        if mine is None or other is None:
            return None
        return not mine > other
