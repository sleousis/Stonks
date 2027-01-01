"""QuantMomentum — Gray & Vogel's *Quantitative Momentum* (BL-38).

Rules, on adjusted daily closes:

1. **12-2 momentum.** ``r = C[t-21] / C[t-252] - 1``: the past year's
   return skipping the most recent month (the one-month reversal).
2. **Top decile.** Keep the best ``top_pct`` of the universe by ``r``.
3. **Frog in the pan.** Among those winners keep the ``id_keep_pct`` with the
   lowest information discreteness ``ID = sign(r) * (%neg - %pos)`` over the
   same window: momentum built from many small moves, which investors
   underreact to, rather than a few headline jumps.
4. **Equal weight, long only**, through the ``equal_weight_top_n``
   constructor.
5. **Quarterly rebalance** on the last session of February, May, August and
   November, ahead of quarter-end window dressing and tax-loss selling. The
   picks of that session stand until the next one.

Optional ``absolute_momentum`` drops winners whose own ``r <= 0``. There
is no market filter here: compose one with a regime wrapper.

Universe: ``estimate_return`` ranks the whole universe (the ``universe``
param, or every daily-bar ticker in the lake) on the rebalance session and
answers 1.0 for the selected names, ``None`` otherwise, until the next one,
so every portfolio that follows it keeps the quarterly rhythm.
:meth:`score_universe` is the same selection over explicit tickers.
A ticker is ranked only with ``formation_bars + 1`` bars of history (names
listed mid-window wait) and a last bar no older than
:data:`~stonks.strategies._common.MAX_STALENESS_DAYS`
(delisted names drop out). Run it on daily bars with
``rebalance_every_bars = 1`` so the rebalance session is not skipped.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from stonks.core.interval import Interval
from stonks.core.params import ParameterSpec
from stonks.features.momentum import (
    formation_window,
    information_discreteness,
    trailing_return_skip,
)
from stonks.strategies._common import is_fresh
from stonks.strategies.examples._cross_section import (
    _MonthEndStrategy,
    bars_since_anchor,
    rebalance_months_spec,
    session_cutoff,
    universe_spec,
)

_EPS = 1e-9


def select_quant_momentum(
    stats: Mapping[str, tuple[float, float]],
    top_pct: float,
    id_keep_pct: float,
    *,
    absolute_momentum: bool = False,
) -> list[str]:
    """Tickers kept from ``{ticker: (r, ID)}``: the top ``top_pct`` by ``r``
    (at least one), optionally only those with ``r > 0``, then the
    ``id_keep_pct`` of those with the lowest ID (at least one). Sorted by
    ticker; ties break by ticker."""
    if not stats:
        return []
    n_top = max(1, math.ceil(top_pct * len(stats) - _EPS))
    winners = sorted(stats, key=lambda t: (-stats[t][0], t))[:n_top]
    if absolute_momentum:
        winners = [t for t in winners if stats[t][0] > 0]
    if not winners:
        return []
    n_keep = max(1, math.ceil(id_keep_pct * len(winners) - _EPS))
    return sorted(sorted(winners, key=lambda t: (stats[t][1], -stats[t][0], t))[:n_keep])


class QuantMomentum(_MonthEndStrategy):
    id = "quant_momentum"
    title = "Steady momentum"
    summary = "Holds stocks with the strongest year of gains built from many small, steady moves."
    hypothesis = (
        "Investors underreact to information that arrives gradually, so stocks "
        "with the strongest 12-2 month returns built from many small moves keep "
        "outperforming for the next quarter; the losers are those who anchor on "
        "old prices. Fails in sharp momentum crashes (market rebounds after a "
        "bear market, when past losers rally hardest)."
    )
    alpha_family = "trend"
    premise = "trend"
    label_horizon_bars = 63
    # C[t-252] needs 252 bars before today's: 253 closes. The skipped month
    # lies inside that window, so it adds nothing (the backlog's 273 counted
    # it twice), and Barroso vol scaling (126 bars) is not implemented.
    required_history_bars = 253 + bars_since_anchor("2,5,8,11")

    def param_metadata(self) -> dict[str, int]:
        p = self.params
        return {
            "required_history_bars": self._history_from(int(p["formation_bars"]) + 1),
        }

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        if int(self.params["skip_bars"]) >= int(self.params["formation_bars"]):
            raise ValueError("skip_bars must be shorter than formation_bars")

    @classmethod
    def parameter_spec(cls):
        return [
            ParameterSpec(
                name="formation_bars",
                kind="int",
                default=252,
                bounds=(126, 504),
                description="Bars back to the start of the momentum window (t-252).",
            ),
            ParameterSpec(
                name="skip_bars",
                kind="int",
                default=21,
                bounds=(0, 63),
                description="Most recent bars skipped (the one-month reversal).",
            ),
            ParameterSpec(
                name="top_pct",
                kind="float",
                default=0.10,
                bounds=(0.02, 0.5),
                description="Fraction of the universe kept by momentum.",
            ),
            ParameterSpec(
                name="id_keep_pct",
                kind="float",
                default=0.5,
                bounds=(0.1, 1.0),
                description="Fraction of the winners kept by lowest information discreteness.",
            ),
            ParameterSpec(
                name="absolute_momentum",
                kind="bool",
                default=False,
                tunable=False,
                description="Only hold winners whose own 12-2 return is positive.",
            ),
            rebalance_months_spec("2,5,8,11"),
            universe_spec(),
        ]

    # ---- signals -----------------------------------------------------------------

    def score_universe(self, tickers: Sequence[str], as_of: Any, lake: Any) -> dict[str, float]:
        """``{ticker: 1.0}`` for the names held from ``tickers`` as of ``as_of``."""
        stats = {}
        for ticker in dict.fromkeys(tickers):
            s = self._stats(ticker, as_of, lake)
            if s is not None:
                stats[ticker] = s
        kept = select_quant_momentum(
            stats,
            float(self.params["top_pct"]),
            float(self.params["id_keep_pct"]),
            absolute_momentum=bool(self.params["absolute_momentum"]),
        )
        return dict.fromkeys(kept, 1.0)

    # ---- internals ---------------------------------------------------------------

    def _stats(self, ticker: str, as_of: Any, lake: Any) -> tuple[float, float] | None:
        """``(r, ID)`` for ``ticker`` from bars dated on or before ``as_of``."""
        formation, skip = int(self.params["formation_bars"]), int(self.params["skip_bars"])
        _, cutoff = session_cutoff(as_of)
        cache = self._bar_caches.for_lake(lake)
        if not is_fresh(cache, ticker, cutoff):
            return None
        closes = cache.last_n_closes(ticker, Interval.DAY_1, cutoff, formation + 1)
        r = trailing_return_skip(closes, formation, skip)
        if r is None:
            return None
        discreteness = information_discreteness(formation_window(closes, formation, skip))
        return None if discreteness is None else (r, discreteness)
