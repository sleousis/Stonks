"""Cached factor panels (roadmap 22.2).

:class:`FactorEngine` is the one way research code gets a panel: it keys
the panel by factor, universe, window, interval and sampled dates plus a
fingerprint of the data read (:mod:`stonks.factors.cache`), serves a hit
from the cache and computes a miss. A factor over a point-in-time view is
never cached (its fingerprint is unknown); the view's own session memo
covers that case.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Iterator, Sequence
from datetime import timedelta
from typing import Any

import pandas as pd

from stonks.core.cancel import checkpoint
from stonks.core.timeutil import day_end, day_start
from stonks.factors.base import ExpressionFactor, Factor, ScorecardFactor, ScorecardTable
from stonks.factors.cache import PanelCache, PanelKey, data_fingerprint, slot_of
from stonks.factors.engine import PanelRequest, warmup_days
from stonks.factors.leaf_panels import iter_node_panels
from stonks.logging import get_logger

__all__ = ["BATCH_CELLS", "FactorEngine"]

_log = get_logger("stonks.factors.panels")

#: The most values (dates by tickers by factors) computed from one read, a
#: quarter of a gigabyte.
BATCH_CELLS = 32_000_000


def _bars_in(request: PanelRequest) -> int:
    """The most bars a name can have in the window."""
    days = (request.end - request.start).days + 1
    return math.ceil(days / (request.interval.to_timedelta() / timedelta(days=1)))


class FactorEngine:
    """Panels of any :class:`Factor` over one lake, through an optional cache."""

    def __init__(self, lake: Any, cache: PanelCache | None = None) -> None:
        self.lake = lake
        self.cache = cache
        #: The newest table of each scorecard, with what it was computed for.
        self._scorecards: dict[Hashable, tuple[Hashable, ScorecardTable]] = {}

    def panel(
        self,
        factor: Factor,
        request: PanelRequest,
        dates: pd.DatetimeIndex | None = None,
    ) -> pd.DataFrame:
        """Dates by tickers for ``request`` (at ``dates`` only, when given)."""
        return next(self.panels([factor], request, dates))

    def panels(
        self,
        factors: Sequence[Factor],
        request: PanelRequest,
        dates: pd.DatetimeIndex | None = None,
    ) -> Iterator[pd.DataFrame]:
        """:meth:`panel` of each of ``factors``, in their order. Formulas
        share one read of the bars, and factors that read one scorecard
        share its table while the data stays the same. A whole-window factor
        is computed and cached for every bar and sliced to ``dates``; a
        per-date factor is computed at ``dates``. At most
        :data:`BATCH_CELLS` values are held at a time, so many factors on a
        big universe take a few reads."""
        rows = len(dates) if dates is not None and self.cache is None else _bars_in(request)
        size = max(1, BATCH_CELLS // max(1, rows * len(request.universe)))
        for at in range(0, len(factors), size):
            for panel in self._batch(factors[at : at + size], request, dates):
                yield panel if dates is None else panel.reindex(pd.DatetimeIndex(dates))

    def _batch(
        self, factors: Sequence[Factor], request: PanelRequest, dates: pd.DatetimeIndex | None
    ) -> Iterator[pd.DataFrame]:
        found: dict[int, pd.DataFrame] = {}
        plans: list[tuple[pd.DatetimeIndex | None, str | None, PanelKey | None]] = []
        for i, factor in enumerate(factors):
            # only a panel that is kept is worth computing for every bar
            sample = None if factor.whole_window and self.cache is not None else dates
            fingerprint = self._fingerprint(factor, request)
            key = self._key(factor, request, sample, fingerprint)
            plans.append((sample, fingerprint, key))
            if self.cache is not None and key is not None:
                kept = self.cache.get(key)
                if kept is not None:
                    _log.debug("factor.cache.hit", factor=factor.id)
                    found[i] = kept
        formulas = {
            i: factor.node
            for i, factor in enumerate(factors)
            if i not in found and isinstance(factor, ExpressionFactor)
        }
        shared = iter_node_panels(
            list(formulas.values()), self.lake, request, None if self.cache is not None else dates
        )
        for i, factor in enumerate(factors):
            if i in found:
                yield found.pop(i)
                continue
            sample, fingerprint, key = plans[i]
            panel = (
                next(shared)
                if i in formulas
                else self._compute(factor, request, sample, fingerprint)
            )
            # a read the cancel interrupted may have been taken for missing data
            checkpoint()
            if self.cache is not None and key is not None:
                self.cache.put(key, panel)
            yield panel

    def _compute(
        self,
        factor: Factor,
        request: PanelRequest,
        sample: pd.DatetimeIndex | None,
        fingerprint: str | None,
    ) -> pd.DataFrame:
        if not isinstance(factor, ScorecardFactor) or fingerprint is None:
            return factor.panel(self.lake, request, sample)
        wanted = (request, None if sample is None else tuple(sample), fingerprint)
        held = self._scorecards.get(factor.scorecard)
        if held is None or held[0] != wanted:
            held = (wanted, factor.scorecard_table(self.lake, request, sample))
            checkpoint()
            self._scorecards[factor.scorecard] = held
        return held[1].panel(factor.metric)

    def _fingerprint(self, factor: Factor, request: PanelRequest) -> str | None:
        """What the data behind the panel looks like now; ``None`` when
        nothing is kept or the lake cannot say."""
        if self.cache is None and not isinstance(factor, ScorecardFactor):
            return None
        warm = max(warmup_days(factor.lookback_bars, request.interval), factor.bar_days)
        others = [t for t in factor.reference_tickers if t not in request.universe]
        return data_fingerprint(
            self.lake,
            [*request.universe, *others],
            request.interval.code,
            day_start(request.start - timedelta(days=warm)),
            day_end(request.end),
            tables=factor.tables,
            membership=request.membership,
        )

    def _key(
        self,
        factor: Factor,
        request: PanelRequest,
        sample: pd.DatetimeIndex | None,
        fingerprint: str | None,
    ) -> PanelKey | None:
        if self.cache is None or fingerprint is None:
            return None
        extra = {
            "universe_id": request.universe_id,
            "dates": None if sample is None else [str(d) for d in sample],
        }
        slot = slot_of(
            factor.cache_token,
            request.universe,
            (request.start, request.end),
            request.interval.code,
            extra,
        )
        return PanelKey(slot, fingerprint)
