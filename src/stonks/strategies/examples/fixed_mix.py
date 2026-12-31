"""FixedMix: a typed share per name, traded back to on a rhythm or past a
drift limit (REQ-LEAD-DRAW-2).

1. **The target** is one :class:`~stonks.portfolio.mix.FixedMix`: a share
   per name, at most 100% in all. The rest stays in cash. A regular
   investing plan spends new money toward the same weights
   (:func:`~stonks.portfolio.contributions.allocate_contribution`).
2. **The first decision** with a price buys the mix.
3. **After that** the book is traded back to the mix on the last session of
   each ``rhythm`` period, and on any day when a name is further than
   ``drift_limit`` from its share. Either can be off (``never``, 0).
4. **A name without a price** keeps its share in cash and is bought from it
   on the first day it has one. The other names are left alone then. When
   a name the book holds has no price, the value of the book is unknown, so
   nothing trades on that day.

A mix claims no edge: it is a benchmark to beat, and the classic one is 60%
stocks and 40% bonds.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.core.types import Order, Portfolio
from stonks.features.rhythm import RHYTHMS, is_decision_day
from stonks.portfolio.mix import FixedMix as MixTarget
from stonks.portfolio.mix import fill_in
from stonks.portfolio.orders import orders_from_targets
from stonks.strategies.base import BaseStrategy
from stonks.strategies.block import constant_block
from stonks.strategies.examples._cross_section import session_cutoff

NEVER = "never"


class FixedMix(BaseStrategy):
    id = "fixed_mix"
    title = "Fixed mix"
    summary = (
        "Holds the shares you type, such as 60% stocks and 40% bonds, and trades back to them "
        "on a calendar rhythm or when a name drifts too far."
    )
    hypothesis = (
        "A benchmark, not a bet: stocks and bonds each earn a risk premium and often "
        "fall at different times, so a fixed mix gives a smoother ride than stocks "
        "alone. Trading back to the mix keeps the risk where it was chosen. It fails "
        "when both fall together, such as in 2022."
    )
    alpha_family = "benchmark"
    premise = "none"
    label_horizon_bars = 21
    sizes_itself = True
    applicable_asset_classes = ("equity", "bond", "commodity", "crypto")
    parallel_scoring = True

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        #: The target, the same object a plan spends money toward.
        self.mix = MixTarget.parse(self.params["mix"])

    @classmethod
    def parameter_spec(cls):
        return [
            ParameterSpec(
                name="mix",
                kind="categorical",
                default="SPY.US 60%, AGG.US 40%",
                bounds=None,
                tunable=False,
                description="Each name with its share, at most 100% in all. The rest is cash.",
            ),
            ParameterSpec(
                name="rhythm",
                kind="categorical",
                default="quarterly",
                bounds=[*RHYTHMS, NEVER],
                tunable=False,
                description="How often the book is traded back to the mix, at the end of the "
                "period.",
            ),
            ParameterSpec(
                name="drift_limit",
                kind="float",
                default=0.0,
                bounds=(0.0, 0.5),
                tunable=False,
                description="Also trade back when a name is this far from its share. 0 is off.",
                unit="fraction",
            ),
        ]

    def traded_tickers(self) -> tuple[str, ...]:
        return tuple(self.mix.weights)

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        """The name's share, so a portfolio that sizes by score keeps the
        proportions."""
        return self.mix.weights.get(ticker)

    def score_block(
        self, tickers: Sequence[str], stamps: Sequence[datetime], lake: Any
    ) -> dict[str, np.ndarray]:
        """:meth:`estimate_return` for every ticker and stamp at once
        (REQ-LEAD-SPEED-5)."""
        return constant_block(tickers, stamps, self.mix.weights)

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        day, _ = session_cutoff(as_of)
        targets = self._targets(day, portfolio, prices)
        if targets is None:
            return []
        return orders_from_targets(
            targets,
            portfolio,
            prices,
            buffer_fraction=0.0,
            as_of=day,
            strategy_id=self.id,
        )

    def _targets(
        self, day: Any, portfolio: Portfolio, prices: Mapping[str, float]
    ) -> Mapping[str, float] | None:
        """What to trade to on ``day``, ``None`` for nothing."""
        held = {t for t, q in portfolio.positions.items() if q}
        drift = self.mix.drift(portfolio, prices)
        if held and drift is None:
            return None  # a held name has no price: the book's value is unknown
        rhythm, limit = self.params["rhythm"], float(self.params["drift_limit"])
        due = not held & set(self.mix.weights)  # the first buy
        due = due or (rhythm != NEVER and is_decision_day(day, rhythm, portfolio.last_decided))
        due = due or (limit > 0 and drift is not None and drift > limit)
        return self.mix.weights if due else fill_in(self.mix.weights, portfolio, prices)
