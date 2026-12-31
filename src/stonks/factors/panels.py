"""Cached factor panels (roadmap 22.2).

:class:`FactorEngine` is the one way research code gets a panel: it keys
the panel by factor, universe, window, interval and sampled dates plus a
fingerprint of the data read (:mod:`stonks.factors.cache`), serves a hit
from the cache and computes a miss. A factor over a point-in-time view is
never cached (its fingerprint is unknown); the view's own session memo
covers that case.
"""

from __future__ import annotations

from collections.abc import Hashable
from datetime import timedelta
from typing import Any

import pandas as pd

from stonks.core.cancel import checkpoint
from stonks.core.timeutil import day_end, day_start
from stonks.factors.base import Factor, ScorecardFactor, ScorecardTable
from stonks.factors.cache import PanelCache, PanelKey, data_fingerprint, slot_of
from stonks.factors.engine import PanelRequest, warmup_days
from stonks.logging import get_logger

__all__ = ["FactorEngine"]

_log = get_logger("stonks.factors.panels")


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
        """Dates by tickers for ``request`` (at ``dates`` only, when given).
        A whole-window factor is computed and cached for every bar and
        sliced to ``dates``; a per-date factor is computed at ``dates``.
        Factors that read one scorecard share its table while the data
        stays the same."""
        sample = None if factor.whole_window or dates is None else dates
        fingerprint = self._fingerprint(factor, request)
        key = self._key(factor, request, sample, fingerprint)
        panel = self.cache.get(key) if (self.cache is not None and key is not None) else None
        if panel is None:
            panel = self._compute(factor, request, sample, fingerprint)
            # a read the cancel interrupted may have been taken for missing data
            checkpoint()
            if self.cache is not None and key is not None:
                self.cache.put(key, panel)
        else:
            _log.debug("factor.cache.hit", factor=factor.id)
        if dates is not None:
            panel = panel.reindex(pd.DatetimeIndex(dates))
        return panel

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
