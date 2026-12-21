"""The three benchmark cases and the one trading rule every engine runs
(REQ-LEAD-SPEED-1, docs/benchmarks/engines.md).

The rule, the same in every engine:

- For each ticker, at the close of each bar: the mean of the last ``fast``
  closes and the mean of the last ``slow`` closes (``slow`` closes needed).
- Fast above slow and no shares held: buy ``floor(slot / close)`` shares.
- Fast not above slow and shares held: sell them all.
- Orders are market orders filled at the next bar's open.
- Each filled order pays the fixed fee of :class:`CostRule`. Nothing else.
- ``slot`` is ``capital * slot_share / tickers``, so the book never needs
  more cash than it has unless the opens gap far above the closes.
- The final value is cash plus the shares held at the last close.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Literal

#: The seed of every generated bar. Changing it changes every result.
SEED = 20261221

CaseId = Literal["daily_ma", "minute_ma", "sweep"]


@dataclass(frozen=True)
class CostRule:
    """The cost every engine charges: a fixed fee per filled order."""

    fee_per_order: float = 1.0


@dataclass(frozen=True)
class Case:
    id: CaseId
    title: str
    interval: Literal["1d", "1m"]
    tickers: int
    bars: int
    #: Parameter sets run one after another (1 except for the sweep).
    trials: int = 1
    fast: int = 10
    slow: int = 30
    capital: float = 1_000_000.0
    slot_share: float = 0.9

    @property
    def slot(self) -> float:
        return self.capital * self.slot_share / self.tickers

    @property
    def total_bars(self) -> int:
        """Bars read by one trial, the unit of bars per second."""
        return self.tickers * self.bars

    def scaled(self, scale: float) -> Case:
        """The same case with fewer tickers and bars, for a quick look or a
        test. A scaled run is never a published result."""
        if scale >= 1.0:
            return self
        return replace(
            self,
            tickers=max(2, math.ceil(self.tickers * scale)),
            bars=max(self.slow + 20, math.ceil(self.bars * scale)),
            trials=max(2, math.ceil(self.trials * scale)) if self.trials > 1 else 1,
        )

    def trial_params(self) -> list[tuple[int, int]]:
        """``(fast, slow)`` of each trial: a grid that walks fast from 2 and
        slow from fast + 5, the same list in every engine."""
        if self.trials == 1:
            return [(self.fast, self.slow)]
        out: list[tuple[int, int]] = []
        fast = 2
        while len(out) < self.trials:
            for slow in range(fast + 5, fast + 5 + 40):
                out.append((fast, slow))
                if len(out) == self.trials:
                    break
            fast += 1
        return out


#: 20 years of 252 sessions, a year of 390-minute sessions, and 1,000
#: trials on 5 years of 50 tickers.
CASES: dict[str, Case] = {
    "daily_ma": Case("daily_ma", "500 tickers, 20 years of daily bars", "1d", 500, 5_040),
    "minute_ma": Case("minute_ma", "50 tickers, a year of minute bars", "1m", 50, 98_280),
    "sweep": Case("sweep", "1,000 trials, 50 tickers, 5 years daily", "1d", 50, 1_260, 1_000),
}
