"""The ``forecast_signal`` example strategy (roadmap 23.11): it trades a
forecaster's view through the seam."""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.features.forecasters._pretrained import ModelUnavailableError
from stonks.features.forecasters.base import Forecaster
from stonks.features.forecasters.runtime import BatchBudget
from stonks.lab.catalog import strategy_catalog
from stonks.strategies.examples.forecast_signal import ForecastSignal
from stonks.strategies.soft_fail import is_ticker_failure
from tests.fixtures.forecasting import ArForecaster, ar_lake

TICKERS = ["F00", "F01", "F02"]


@pytest.fixture(scope="module")
def lake():
    lake = ar_lake(":memory:", TICKERS, periods=300, phi=0.5)
    yield lake
    lake.close()


def _last_day(lake):
    return pd.Timestamp(lake.sql("SELECT MAX(date) AS d FROM prices").iloc[0]["d"]).date()


def test_catalogued_with_a_hypothesis_and_the_model_choices():
    assert strategy_catalog()["forecast_signal"] is ForecastSignal
    spec = {p.name: p for p in ForecastSignal.parameter_spec()}
    assert spec["model"].default == "theta"
    assert not spec["model"].tunable  # a model is a hypothesis, not a knob
    assert "chronos_bolt" in spec["model"].bounds
    assert ForecastSignal.hypothesis


def test_forecast_models_names_the_pinned_model():
    assert ForecastSignal.forecast_models({}) == ("theta",)
    assert ForecastSignal.forecast_models({"model": "chronos_2"}) == ("chronos_2",)


def test_forecaster_goes_through_the_registry():
    s = ForecastSignal({"model": "ets"})
    assert isinstance(s.forecaster(), Forecaster)
    assert s.forecaster().name == "ets"
    assert s.forecast_horizon == 5


def test_signal_is_the_forecast_log_return_and_long_only(lake, monkeypatch):
    s = ForecastSignal({"horizon": 1, "context_bars": 32})
    model = ArForecaster(phi=0.5)
    monkeypatch.setattr(s, "_model", model)
    day = _last_day(lake)
    values = {t: s.estimate_return(t, day, lake) for t in TICKERS}
    assert model.calls == len(TICKERS)
    feats = s.extract_features("F00", day, lake).values
    assert "forecast_return" in feats and "prob_up" in feats
    for t, v in values.items():
        r = s.extract_features(t, day, lake).values["forecast_return"]
        assert (v is None) == (r <= 0)
        if v is not None:
            assert v == pytest.approx(r)


def test_min_prob_up_filters_weak_views(lake, monkeypatch):
    s = ForecastSignal({"horizon": 1, "context_bars": 32, "min_prob_up": 0.95})
    monkeypatch.setattr(s, "_model", ArForecaster(phi=0.5))
    assert all(s.estimate_return(t, _last_day(lake), lake) is None for t in TICKERS)


def test_reads_no_bar_after_as_of(lake, monkeypatch):
    seen = []

    class Spy(ArForecaster):
        def predict_batch(self, contexts, horizon, levels=None):
            seen.extend(pd.to_datetime(c["timestamp"]).max() for c in contexts)
            return super().predict_batch(contexts, horizon)

    s = ForecastSignal({"horizon": 1, "context_bars": 32})
    monkeypatch.setattr(s, "_model", Spy())
    day = pd.bdate_range("2023-01-02", periods=300)[200].date()
    s.estimate_return("F01", day, lake)
    assert seen and max(seen).date() <= day


def test_short_history_gives_no_signal(lake):
    s = ForecastSignal({"context_bars": 64})
    early = pd.bdate_range("2023-01-02", periods=300)[10].date()
    assert s.estimate_return("F00", early, lake) is None
    r = s.estimate_return("F00", _last_day(lake), lake)
    assert r is None or math.isfinite(r)


def test_a_missing_optional_model_is_a_failure_of_the_whole_strategy(lake, monkeypatch):
    """Not "no signal": that would sell what the strategy holds. And not one
    ticker's failure: every other ticker needs the same model."""
    s = ForecastSignal({"model": "chronos_bolt"})
    monkeypatch.setattr(
        type(s.forecaster()), "unavailable_reason", classmethod(lambda cls: "not installed")
    )
    for ticker in TICKERS:  # the second ticker says so too
        with pytest.raises(ModelUnavailableError, match="not installed") as caught:
            s.estimate_return(ticker, _last_day(lake), lake)
        assert not is_ticker_failure(caught.value)


def test_a_forecast_past_its_time_budget_fails_its_ticker(lake, monkeypatch):
    s = ForecastSignal({"horizon": 1, "context_bars": 32})
    monkeypatch.setattr(s, "_model", ArForecaster(phi=0.5))
    monkeypatch.setattr(s, "_budget", BatchBudget(5.0))
    monkeypatch.setattr(s._budget, "run", lambda key, fn: None)
    with pytest.raises(TimeoutError, match="F00") as caught:
        s.estimate_return("F00", _last_day(lake), lake)
    assert is_ticker_failure(caught.value)


def test_runs_end_to_end_with_the_baseline(lake):
    s = ForecastSignal({"horizon": 3, "context_bars": 48})
    out = [s.estimate_return(t, _last_day(lake), lake) for t in TICKERS]
    assert all(v is None or (math.isfinite(v) and v > 0) for v in out)
    assert np.isfinite(
        [s.extract_features(t, _last_day(lake), lake).values["forecast_return"] for t in TICKERS]
    ).all()


# ---- the forecast behind a decision (REQ-ADV-FCAST-19, FCAST-17) ----------------------


def test_each_forecast_is_kept_for_the_decision_it_feeds(lake, monkeypatch):
    s = ForecastSignal({"horizon": 1, "context_bars": 32})
    monkeypatch.setattr(s, "_model", ArForecaster(phi=0.5))
    day = _last_day(lake)
    for t in TICKERS:
        s.estimate_return(t, day, lake)
    notes = s.decision_notes()
    assert set(notes) == set(TICKERS)
    note = notes["F00"]["forecast"]
    assert set(note) == {
        "model",
        "model_id",
        "weights_revision",
        "context_end",
        "made_at",
        "horizon",
        "forecast_return",
        "prob_up",
    }
    assert pd.Timestamp(note["context_end"]).date() <= day
    assert note["horizon"] == 1 and note["made_at"]
    # a later decision date starts afresh
    earlier = pd.bdate_range("2023-01-02", periods=300)[200].date()
    s.estimate_return("F01", earlier, lake)
    assert set(s.decision_notes()) == {"F01"}
    # a day on which no ticker gets a forecast has no note, never an old one
    assert s.estimate_return("F01", date(2030, 1, 2), lake) is None
    assert s.decision_notes() == {}


def test_the_forecast_strategy_counts_its_batches_on_the_job(lake, monkeypatch):
    from stonks.core.progress import ProgressTracker, tracking

    s = ForecastSignal({"horizon": 1, "context_bars": 32})
    monkeypatch.setattr(s, "_model", ArForecaster(phi=0.5))
    tracker = ProgressTracker(label="Lab run")
    tracker.start()
    with tracking(tracker):
        for t in TICKERS:
            s.estimate_return(t, _last_day(lake), lake)
    assert s._progress is not None and s._progress.batches == len(TICKERS)
    assert "forecast batch 3 (F02)" in str(tracker.snapshot())
    assert s.__getstate__()["_progress"] is None
