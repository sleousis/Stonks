"""Forecasting weights load only from the local cache in runs, a missing
weight fails fast with a plain message (REQ-ADV-FCAST-9), and the lab
manifest records each model's weights revision so ``lab verify`` reruns
with the same weights (REQ-ADV-FCAST-16). A fake model and a fake cache:
nothing downloads."""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar

import numpy as np
import pandas as pd
import pytest

from stonks.features.forecasters import _weights
from stonks.features.forecasters._pretrained import ModelUnavailableError, PretrainedForecaster
from stonks.features.forecasters.base import Forecast, Forecaster
from stonks.features.forecasters.registry import forecaster_classes
from stonks.features.forecasters.runtime import (
    DeviceProbe,
    ForecastRuntimeSettings,
    model_options,
    pin_weights,
)
from stonks.lab.manifest import forecaster_identities
from stonks.lab.preflight import forecast_unavailable_issues
from stonks.lab.verify import VerifyTarget, verify, weights_pins
from stonks.strategies.examples.forecast_signal import ForecastSignal

SHA = "a" * 40
OTHER = "b" * 40


def fake_cache(root, model_id: str, sha: str = SHA, branch: str = "main") -> None:
    """A Hugging Face cache entry for ``model_id`` at ``sha``."""
    repo = root / ("models--" + model_id.replace("/", "--"))
    (repo / "snapshots" / sha).mkdir(parents=True, exist_ok=True)
    (repo / "refs").mkdir(exist_ok=True)
    (repo / "refs" / branch).write_text(sha)


@pytest.fixture
def cache(tmp_path, monkeypatch):
    root = tmp_path / "hub"
    root.mkdir()
    monkeypatch.setenv("HF_HUB_CACHE", str(root))
    return root


class Fake(PretrainedForecaster):
    """A pretrained model with no name, so the registry never sees it."""

    pretrained: ClassVar[bool] = True
    release_date: ClassVar[date | None] = date(2025, 1, 1)
    default_model_id: ClassVar[str] = "org/fake-model"
    loads: ClassVar[list[dict[str, Any]]] = []

    def _load(self) -> Any:
        Fake.loads.append(self._hub_options(self.model_id))
        return object()

    def predict_batch(self, contexts, horizon, levels=(0.1, 0.5, 0.9)):
        self.model()
        return [Forecast(1.0, tuple(levels), np.ones((len(levels), horizon))) for _ in contexts]


@pytest.fixture(autouse=True)
def _reset():
    Fake.loads = []


# ---- the cache -------------------------------------------------------------------------


def test_the_cache_answers_the_revision_without_the_network(cache, tmp_path):
    assert _weights.cached_revision("org/fake-model") is None
    fake_cache(cache, "org/fake-model")
    assert _weights.cached_revision("org/fake-model") == SHA
    assert _weights.cached_revision("org/fake-model", SHA) == SHA
    assert _weights.cached_revision("org/fake-model", OTHER) is None  # not downloaded
    folder = tmp_path / "weights"
    folder.mkdir()
    (folder / "model.safetensors").write_bytes(b"12345")
    first = _weights.cached_revision(str(folder))
    assert first is not None and first.startswith("local-")
    (folder / "model.safetensors").write_bytes(b"123456")
    assert _weights.cached_revision(str(folder)) != first  # the folder changed


# ---- cache only, fail fast (FCAST-9) -------------------------------------------------------


def test_a_missing_weight_fails_fast_with_the_fetch_command(cache):
    model = Fake(local_files_only=True)
    with pytest.raises(ModelUnavailableError, match="huggingface-cli download org/fake-model"):
        model.model()
    assert Fake.loads == []  # never reached for the weights


def test_cached_weights_load_once_and_time_the_load(cache):
    fake_cache(cache, "org/fake-model")
    model = Fake(local_files_only=True)
    model.model()
    model.model()
    assert Fake.loads == [{"local_files_only": True}]
    assert model.load_seconds is not None and model.load_seconds >= 0


def test_runs_load_from_the_cache_unless_downloads_are_on(monkeypatch):
    class Probe(DeviceProbe):
        def gpu_available(self) -> bool:
            return False

        def assistant_busy(self, within_seconds: float) -> bool:
            return False

    off = model_options("chronos_bolt", ForecastRuntimeSettings(), Probe())
    assert off["local_files_only"] is True
    on = model_options("chronos_bolt", ForecastRuntimeSettings(download_weights=True), Probe())
    assert on["local_files_only"] is False
    assert model_options("theta", ForecastRuntimeSettings(), Probe()) == {}
    with pin_weights({"chronos_bolt": SHA}):
        assert model_options("chronos_bolt", ForecastRuntimeSettings(), Probe())["revision"] == SHA
    assert "revision" not in model_options("chronos_bolt", ForecastRuntimeSettings(), Probe())


def test_the_lab_refuses_a_model_whose_weights_are_not_here(cache, monkeypatch):
    monkeypatch.setattr(Forecaster, "unavailable_reason", classmethod(lambda cls: None))

    class Uses:
        @classmethod
        def forecast_models(cls, params):
            return [params["model"]]

    (issue,) = forecast_unavailable_issues(Uses, {"model": "chronos_bolt"})
    assert issue.code == "forecast_unavailable"
    assert "amazon/chronos-bolt-small" in issue.message
    fake_cache(cache, "amazon/chronos-bolt-small")
    assert forecast_unavailable_issues(Uses, {"model": "chronos_bolt"}) == []
    assert forecast_unavailable_issues(Uses, {"model": "theta"}) == []


def test_an_installed_model_with_no_weights_says_how_to_fetch_them(cache, monkeypatch):
    """The model list sends people to a row to see what is missing."""
    from stonks.app.forecast_fan import forecaster_catalog

    monkeypatch.setattr(Forecaster, "unavailable_reason", classmethod(lambda cls: None))
    bolt = next(f for f in forecaster_catalog() if f.name == "chronos_bolt")
    assert bolt.installed and bolt.weights_cached is False
    assert bolt.install_hint is not None
    assert "huggingface-cli download amazon/chronos-bolt-small" in bolt.install_hint
    fake_cache(cache, "amazon/chronos-bolt-small")
    ready = next(f for f in forecaster_catalog() if f.name == "chronos_bolt")
    assert ready.weights_cached is True and ready.install_hint is None


# ---- the manifest and verify (FCAST-16) --------------------------------------------------


def test_the_manifest_names_the_model_and_its_weights_revision(cache):
    fake_cache(cache, "amazon/chronos-bolt-small")
    models = forecaster_identities(ForecastSignal, {"model": "chronos_bolt"})
    assert models == {
        "chronos_bolt": {
            "model": "chronos_bolt",
            "model_id": "amazon/chronos-bolt-small",
            "revision": SHA,
        }
    }
    base = forecaster_identities(ForecastSignal, {"model": "theta"})
    assert base == {"theta": {"model": "theta", "model_id": None, "revision": None}}

    class NoModels:
        pass

    assert forecaster_identities(NoModels, {}) == {}


def test_kronos_records_its_tokenizer_too(cache):
    cls = forecaster_classes()["kronos_small"]
    fake_cache(cache, "NeoQuasar/Kronos-small")
    identity = cls(local_files_only=True).weights_identity()
    assert identity["revision"] == SHA
    assert identity["extra_weights"] == {"NeoQuasar/Kronos-Tokenizer-base": None}


def test_a_pinned_revision_reaches_the_loader(cache):
    fake_cache(cache, "org/fake-model", sha=OTHER, branch="old")
    model = Fake(local_files_only=True, revision=OTHER)
    model.model()
    assert Fake.loads == [{"local_files_only": True, "revision": OTHER}]


def _manifest(revision: str) -> dict[str, Any]:
    return {
        "forecasters": {
            "chronos_bolt": {
                "model": "chronos_bolt",
                "model_id": "amazon/chronos-bolt-small",
                "revision": revision,
            },
            "theta": {"model": "theta", "model_id": None, "revision": None},
        }
    }


def test_verify_pins_the_recorded_weights(cache):
    fake_cache(cache, "amazon/chronos-bolt-small", sha=OTHER)  # main moved on
    (cache / "models--amazon--chronos-bolt-small" / "snapshots" / SHA).mkdir()
    assert weights_pins(_manifest(SHA)) == ({"chronos_bolt": SHA}, [])
    assert weights_pins({}) == ({}, [])


def test_verify_will_not_score_with_other_weights(cache, monkeypatch):
    fake_cache(cache, "amazon/chronos-bolt-small", sha=OTHER)
    pins, missing = weights_pins(_manifest(SHA))
    assert pins == {} and missing == [f"chronos_bolt amazon/chronos-bolt-small@{SHA[:12]}"]

    def boom(*a, **k):  # pragma: no cover - must not run
        raise AssertionError("scored with other weights")

    monkeypatch.setattr("stonks.lab.verify._rescore", boom)
    target = VerifyTarget(
        target="r",
        kind="run",
        class_path="m:C",
        params={},
        manifest=_manifest(SHA),
        objective="sharpe",
        stored_score=1.0,
    )
    report = verify(target, lake=None, settings=None, tolerance=0.05)
    assert report.current_score is None
    assert report.error is not None and "weights it ran with are not on this server" in report.error


def test_verify_will_not_score_with_another_tokenizer(cache):
    """Kronos loads a tokenizer beside its weights. Its revision cannot be
    pinned, so a changed one must read as other weights, not score."""
    fake_cache(cache, "NeoQuasar/Kronos-small")
    fake_cache(cache, "NeoQuasar/Kronos-Tokenizer-base")
    cls = forecaster_classes()["kronos_small"]
    manifest = {"forecasters": {"kronos_small": cls(local_files_only=True).weights_identity()}}
    assert weights_pins(manifest) == ({"kronos_small": SHA}, [])
    fake_cache(cache, "NeoQuasar/Kronos-Tokenizer-base", sha=OTHER)
    pins, missing = weights_pins(manifest)
    assert pins == {}
    assert missing == [f"kronos_small NeoQuasar/Kronos-Tokenizer-base@{SHA[:12]}"]


def test_verify_reruns_inside_the_pin(cache, monkeypatch):
    fake_cache(cache, "amazon/chronos-bolt-small")
    seen = {}

    def rescore(target, lake, settings, objectives):
        seen["options"] = model_options("chronos_bolt", ForecastRuntimeSettings())
        return 1.0

    monkeypatch.setattr("stonks.lab.verify._rescore", rescore)
    target = VerifyTarget(
        target="r",
        kind="run",
        class_path="m:C",
        params={},
        manifest=_manifest(SHA),
        objective="sharpe",
        stored_score=1.0,
    )
    report = verify(target, lake=None, settings=None, tolerance=0.05)
    assert report.current_score == 1.0
    assert seen["options"]["revision"] == SHA


def test_verify_reruns_the_robustness_tests_inside_the_pin(cache, monkeypatch):
    """REQ-LAB-REPRO-8 with REQ-ADV-FCAST-16: the suite forecasts with the
    recorded weights too. Worker processes do not see the pin, so it stays in
    this one. Without those weights it does not run."""
    from stonks.lab.parallel import default_max_workers, resolve_max_workers

    fake_cache(cache, "amazon/chronos-bolt-small")
    seen = []

    def rerun(target, **kwargs):
        options = model_options("chronos_bolt", ForecastRuntimeSettings())
        seen.append((options.get("revision"), resolve_max_workers(None)))
        return []

    monkeypatch.setattr("stonks.lab.verify.rerun_suite", rerun)

    def report(manifest):
        target = VerifyTarget(
            target="r", kind="run", class_path="m:C", params={}, manifest=manifest
        )
        return verify(target, lake=None, settings=None, tolerance=0.05, suite=True)

    assert report(_manifest(SHA)).error is None
    assert seen == [(SHA, 1)]
    gone = report(_manifest(OTHER))
    assert len(seen) == 1
    assert gone.error is not None and "not on this server" in gone.error
    # a run with no model weights keeps its worker processes
    report({})
    assert seen[1][1] == default_max_workers()


def test_a_fake_forecast_still_predicts(cache):
    fake_cache(cache, "org/fake-model")
    f = Fake(local_files_only=True).predict(pd.DataFrame({"close": [1.0] * 20}), 2)
    assert f.horizon == 2
