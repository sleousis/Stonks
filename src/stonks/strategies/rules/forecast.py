"""A forecasting model as a measure of the rules (REQ-FLOW-BLOCK-10).

The number is the change the model expects over the next bars, as a log
return: 0.02 is about 2% up. A stock with fewer bars than the model reads, or
with a missing price among them, has no value. A model that is not installed
here raises, so the strategy says it could not be worked out instead of
saying "no".
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import TYPE_CHECKING

import numpy as np

from stonks.features.forecasters import Forecaster, build_forecaster
from stonks.features.forecasters.registry import get_forecaster_class
from stonks.features.forecasters.runtime import BatchBudget, model_options, runtime_settings

if TYPE_CHECKING:
    from stonks.strategies.rules.spec import ForecastIndicator

#: Contexts one call of a pretrained model gets.
BATCH = 64
_OHLCV = ("open", "high", "low", "close", "volume")


@lru_cache(maxsize=4)
def _model(name: str) -> Forecaster:
    """The model, loaded once per process."""
    return build_forecaster(name, **model_options(name, runtime_settings()))


@lru_cache(maxsize=1)
def _budget() -> BatchBudget:
    return BatchBudget(runtime_settings().batch_seconds)


def forecast_columns(ind: ForecastIndicator) -> tuple[str, ...]:
    return _OHLCV if get_forecaster_class(ind.model).reads_ohlcv else ("close",)


def forecast_values(ind: ForecastIndicator, columns: Mapping[str, np.ndarray]) -> np.ndarray:
    """The expected change on the last bar of every window. ``columns`` holds
    ``(windows, bars)`` arrays, padded with NaN above a name's first bar."""
    rows, bars = columns["close"].shape
    out = np.full(rows, np.nan)
    if bars < ind.context:
        return out
    read = {name: np.asarray(v[:, bars - ind.context :], float) for name, v in columns.items()}
    whole = np.ones(rows, dtype=bool)
    for name, values in read.items():
        whole &= np.isfinite(values).all(axis=1)
        if name != "volume":
            whole &= (values > 0).all(axis=1)
    at = np.flatnonzero(whole)
    if not len(at):
        return out
    model = _model(ind.model)
    if not model.pretrained:
        out[at] = model.expected_returns({n: v[at] for n, v in read.items()}, ind.horizon)
        return np.where(np.isfinite(out), out, np.nan)
    for lo in range(0, len(at), BATCH):
        part = at[lo : lo + BATCH]
        batch = {n: v[part] for n, v in read.items()}
        found = _budget().run(ind.model, lambda b=batch: model.expected_returns(b, ind.horizon))
        if found is None:  # no answer is not "no"
            raise TimeoutError(f"{ind.model} passed its time budget")
        out[part] = found
    return np.where(np.isfinite(out), out, np.nan)
