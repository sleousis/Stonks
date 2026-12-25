"""Forecast models use the GPU when it is free, the assistant first, else
the CPU; each batch has a time budget and a breach fails that ticker
softly and is counted (owner decision ADV6, REQ-ADV-FCAST-10)."""

from __future__ import annotations

import os
import threading
import time

import pytest

from stonks.core.progress import ProgressTracker, tracking
from stonks.features.forecasters.runtime import (
    BatchBudget,
    DeviceProbe,
    ForecastProgress,
    ForecastRuntimeSettings,
    MachineProbe,
    choose_device,
    mark_assistant_active,
    model_options,
    pick_device,
)


class Probe(DeviceProbe):
    def __init__(self, gpu: bool, busy: bool) -> None:
        self.gpu, self.busy = gpu, busy

    def gpu_available(self) -> bool:
        return self.gpu

    def assistant_busy(self, within_seconds: float) -> bool:
        return self.busy


@pytest.mark.parametrize(
    ("device", "gpu", "busy", "want"),
    [
        ("auto", True, False, "cuda"),  # free GPU
        ("auto", True, True, "cpu"),  # the assistant has it first
        ("auto", False, False, "cpu"),  # no GPU
        ("cpu", True, False, "cpu"),  # pinned
        ("cuda", True, True, "cuda"),  # pinned, even while the assistant runs
        ("cuda", False, False, "cpu"),  # pinned but missing: never fail the run
    ],
)
def test_pick_device(device, gpu, busy, want):
    settings = ForecastRuntimeSettings(device=device)
    assert pick_device(settings, Probe(gpu, busy)) == want


def test_the_assistant_mark_reads_busy_until_quiet(tmp_path):
    mark = tmp_path / "assistant.mark"
    now = [time.time()]
    probe = MachineProbe(mark, now=lambda: now[0])
    assert not probe.assistant_busy(300)  # never ran
    mark_assistant_active(mark)
    assert probe.assistant_busy(300)
    os.utime(mark, (now[0] - 301, now[0] - 301))
    assert not probe.assistant_busy(300)


def test_a_pretrained_model_gets_the_device_and_a_baseline_none():
    settings = ForecastRuntimeSettings()
    assert model_options("chronos_bolt", settings, Probe(True, False))["device"] == "cuda"
    assert model_options("chronos_bolt", settings, Probe(True, True))["device"] == "cpu"
    assert model_options("drift", settings, Probe(True, False)) == {}


def test_a_batch_in_budget_returns_its_result():
    budget = BatchBudget(5.0)
    assert budget.run("AAPL.US", lambda: 42) == 42
    assert (budget.stats.calls, budget.stats.breaches) == (1, 0)
    budget.close()


def test_a_breach_fails_the_ticker_softly_and_is_counted():
    release = threading.Event()
    budget = BatchBudget(0.05)
    assert budget.run("SLOW.US", lambda: release.wait(5)) is None
    assert budget.stats.breaches == 1 and budget.stats.failed_tickers == ["SLOW.US"]
    # the slow batch still runs: the next ticker fails at once, not queued
    started = time.monotonic()
    assert budget.run("NEXT.US", lambda: 1) is None
    assert time.monotonic() - started < 0.04
    assert budget.stats.busy == 1 and budget.stats.failed_tickers == ["SLOW.US", "NEXT.US"]
    release.set()
    deadline = time.monotonic() + 5
    while budget._running is not None and not budget._running.done():
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert budget.run("LATER.US", lambda: 2) == 2
    budget.close()


def test_settings_load_from_the_forecast_table():
    from stonks.config import Settings

    s = Settings(forecast={"device": "cpu", "batch_seconds": 5})
    assert (s.forecast.device, s.forecast.batch_seconds) == ("cpu", 5)
    with pytest.raises(ValueError):
        ForecastRuntimeSettings(batch_seconds=0)


def test_the_forecast_strategy_skips_a_ticker_past_its_budget(monkeypatch):
    from stonks.features.forecasters import runtime
    from stonks.strategies.examples import forecast_signal

    monkeypatch.setattr(
        forecast_signal, "runtime_settings", lambda: runtime.ForecastRuntimeSettings()
    )
    strategy = forecast_signal.ForecastSignal({"model": "drift"})
    strategy._budget = BatchBudget(0.05)
    release = threading.Event()
    assert strategy.budget().run("X.US", lambda: release.wait(5)) is None
    assert strategy.budget().stats.breaches == 1
    release.set()
    # the budget never crosses to a worker process
    assert strategy.__getstate__()["_budget"] is None


# ---- the GPU memory cap and the stated slowdown (REQ-ADV-FCAST-18) --------------------


class MemoryProbe(Probe):
    def __init__(self, gpu: bool, busy: bool, free_gb: float | None) -> None:
        super().__init__(gpu, busy)
        self.free_gb = free_gb
        self.capped: list[float] = []

    def gpu_free_gb(self) -> float | None:
        return self.free_gb

    def cap_gpu_memory(self, gb: float) -> None:
        self.capped.append(gb)


def test_the_gpu_needs_the_cap_free_and_the_process_is_held_to_it():
    settings = ForecastRuntimeSettings(gpu_memory_cap_gb=4.0)
    roomy = MemoryProbe(True, False, free_gb=10.0)
    assert model_options("chronos_bolt", settings, roomy)["device"] == "cuda"
    assert roomy.capped == [4.0]
    tight = MemoryProbe(True, False, free_gb=1.5)
    choice = choose_device(settings, tight)
    assert choice.device == "cpu"
    assert "1.5 GB free" in (choice.reason or "")
    assert model_options("chronos_bolt", settings, tight)["device"] == "cpu"
    assert tight.capped == []  # nothing to cap on the CPU


def test_a_fall_back_to_the_cpu_states_why_and_how_much_slower():
    settings = ForecastRuntimeSettings(cpu_slowdown=6)
    busy = choose_device(settings, Probe(True, True))
    assert (busy.device, busy.slowdown) == ("cpu", 6)
    assert busy.note() == (
        "Forecasts run on the CPU, about 6x slower: the assistant is using the GPU"
    )
    pinned = choose_device(ForecastRuntimeSettings(device="cuda"), Probe(False, False))
    assert pinned.device == "cpu" and "not there" in (pinned.reason or "")
    # chosen on purpose, or no GPU at all: nothing to apologise for
    assert choose_device(ForecastRuntimeSettings(device="cpu"), Probe(True, False)).reason is None
    assert choose_device(settings, Probe(False, False)).reason is None
    assert choose_device(settings, Probe(True, False)).note() == "Forecasts run on the GPU"


def test_the_fall_back_shows_on_the_running_job():
    tracker = ProgressTracker(label="Lab run")
    tracker.start()
    with tracking(tracker):
        model_options("chronos_bolt", ForecastRuntimeSettings(), Probe(True, True))
    assert "about 5x slower" in str(tracker.snapshot())


# ---- progress per batch and the first load time (REQ-ADV-FCAST-17) ---------------------


def test_progress_names_the_load_time_once_then_counts_batches():
    tracker = ProgressTracker(label="Lab run")
    tracker.start()
    progress = ForecastProgress("chronos_bolt", "cpu")
    with tracking(tracker):
        progress.loaded(12.34)
        assert "chronos_bolt weights loaded in 12.3 s" in str(tracker.snapshot())
        progress.loaded(99.0)  # said once
        assert "99.0" not in str(tracker.snapshot())
        progress.batch("AAPL.US")
        progress.batch("MSFT.US")
    assert progress.batches == 2
    assert "chronos_bolt on the CPU: forecast batch 2 (MSFT.US)" in str(tracker.snapshot())
    ForecastProgress("theta").batch("X.US")  # no job listening: nothing happens


def test_new_settings_have_safe_defaults():
    s = ForecastRuntimeSettings()
    assert (s.download_weights, s.gpu_memory_cap_gb, s.cpu_slowdown) == (False, 4.0, 5.0)
    with pytest.raises(ValueError):
        ForecastRuntimeSettings(gpu_memory_cap_gb=0)
