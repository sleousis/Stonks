"""A trained ranking model as one factor (REQ-LEAD-RANK-18, P9, P12).

The learning ranker (:mod:`stonks.strategies.examples.learning_ranker`) is
a whole strategy with one fitted model. As a factor in a ranking system the
model must also answer for past dates, and a model fitted on data after a
date knows that date's future. So a *ranking model* is one recipe (factors,
universe, label length) trained again at several cutoffs, and
:class:`RankingModelFactor` scores each date with the newest version it
could have had then:

- ``data_end`` is the last day any training row **or label** read;
- a version may score a date only from the session that lies ``label_bars``
  sessions after ``data_end`` (:func:`usable_from`), a gap at least as long
  as the label itself;
- a date before the first usable version has no score. Nothing older or
  newer stands in for it.

The score is the model's prediction from the names' ranks on that date,
higher is better. Sessions are counted on the US calendar, which for a
market that trades every day only makes the gap longer.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any, Protocol

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.core.timeutil import as_datetime
from stonks.factors.base import Factor, FactorKind, factor_values
from stonks.factors.engine import PanelRequest
from stonks.features.ranking import cross_sectional_ranks
from stonks.features.sessions import is_session

__all__ = [
    "MODEL_PREFIX",
    "ModelVersionRef",
    "RankingModelFactor",
    "usable_from",
    "version_for",
]

#: The start of a ranking model's id, which a ranking system's leaf names.
MODEL_PREFIX = "rkm_"


class Predictor(Protocol):
    def predict(self, x: np.ndarray) -> np.ndarray: ...


@lru_cache(maxsize=1024)
def usable_from(data_end: date, label_bars: int) -> date:
    """The first day a model whose data ended on ``data_end`` may score: the
    session ``label_bars`` sessions later."""
    if label_bars < 1:
        raise ValueError("a label spans at least one session")
    day, left = data_end, label_bars
    while left:
        day += timedelta(days=1)
        if is_session(day):
            left -= 1
    return day


@dataclass(frozen=True)
class ModelVersionRef:
    """One stored version: when its data ended and how to load it."""

    data_end: date
    label_bars: int
    #: Identifies the fitted model (its file digest), for the panel cache.
    digest: str
    load: Callable[[], Predictor]

    @property
    def usable_from(self) -> date:
        return usable_from(self.data_end, self.label_bars)


def version_for(versions: Sequence[ModelVersionRef], day: date) -> ModelVersionRef | None:
    """The newest version that may score ``day``, or ``None``."""
    ready = [v for v in versions if v.usable_from <= day]
    return max(ready, key=lambda v: v.data_end) if ready else None


class RankingModelFactor(Factor):
    """The dated versions of one trained model as a factor (module doc)."""

    kind: FactorKind = "model"
    family = "model"
    direction = 1
    whole_window = False

    def __init__(
        self,
        id: str,
        factors: Sequence[Factor],
        versions: Sequence[ModelVersionRef],
        *,
        name: str = "",
    ) -> None:
        if not factors:
            raise ValueError("a ranking model needs at least one factor")
        self.id = id
        self.description = name or "trained ranking model"
        self.hypothesis = ""
        self.factors = list(factors)
        self.versions = tuple(sorted(versions, key=lambda v: v.data_end))
        classes = set.intersection(*(set(f.asset_classes) for f in factors))
        self.asset_classes = tuple(sorted(classes))
        self.tables = tuple(sorted({t for f in factors for t in f.tables}))
        self.bar_days = max((f.bar_days for f in factors), default=0)
        self.reference_tickers = tuple(sorted({t for f in factors for t in f.reference_tickers}))
        self._loaded: dict[str, Predictor] = {}

    @property
    def cache_token(self) -> str:
        parts = [f.cache_token for f in self.factors]
        parts += [f"{v.data_end}:{v.label_bars}:{v.digest}" for v in self.versions]
        return f"v1:model:{self.id}:{'|'.join(parts)}"

    @property
    def lookback_bars(self) -> int:
        return max(f.lookback_bars for f in self.factors)

    def panel(
        self, lake: Any, request: PanelRequest, dates: pd.DatetimeIndex | None = None
    ) -> pd.DataFrame:
        from stonks.factors.panels import FactorEngine

        found = FactorEngine(lake).panels(self.factors, request, dates)
        panels = {f.id: panel for f, panel in zip(self.factors, found, strict=True)}
        if dates is not None:
            stamps = pd.DatetimeIndex(dates)
        else:
            stamps = pd.DatetimeIndex(sorted({d for p in panels.values() for d in p.index}))
        out = pd.DataFrame(np.nan, index=stamps, columns=list(request.universe), dtype=float)
        for stamp in stamps:
            version = version_for(self.versions, stamp.to_pydatetime().date())
            if version is None:
                continue
            rows = {
                name: panel.loc[stamp] for name, panel in panels.items() if stamp in panel.index
            }
            scores = pd.Series(self._predict(version, stamp, rows), dtype=float)
            out.loc[stamp] = scores.reindex(out.columns).to_numpy()
        return out

    def values_at(
        self,
        lake: Any,
        tickers: Sequence[str],
        as_of: datetime,
        interval: Interval = Interval.DAY_1,
    ) -> dict[str, float]:
        version = version_for(self.versions, as_datetime(as_of).date())
        if version is None or not tickers:
            return {}
        found = factor_values(self.factors, lake, tickers, as_of, interval)
        rows = {
            f.id: pd.Series(got, dtype=float) for f, got in zip(self.factors, found, strict=True)
        }
        return self._predict(version, pd.Timestamp(as_of), rows)

    def _predict(
        self, version: ModelVersionRef, stamp: Any, rows: dict[str, pd.Series]
    ) -> dict[str, float]:
        """The version's scores of the names with at least one value."""
        names = [f.id for f in self.factors]
        frame = pd.DataFrame(rows).reindex(columns=names).astype(float)
        frame = frame.where(np.isfinite(frame)).dropna(how="all")
        if frame.empty:
            return {}
        frame.index = pd.MultiIndex.from_product(
            [[stamp], [str(t) for t in frame.index]], names=["timestamp", "ticker"]
        )
        x = cross_sectional_ranks(frame, names).to_numpy(dtype=float)
        model = self._loaded.get(version.digest)
        if model is None:
            model = self._loaded[version.digest] = version.load()
        got = np.asarray(model.predict(x), dtype=float)
        tickers = frame.index.get_level_values("ticker")
        return {str(t): float(v) for t, v in zip(tickers, got, strict=True) if math.isfinite(v)}
