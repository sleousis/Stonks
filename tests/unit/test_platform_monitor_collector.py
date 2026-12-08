"""The collector and the history store: a slow or failing source never
stops the others, and history stays bounded."""

from __future__ import annotations

import threading
import time

from stonks.platform_monitor.collector import Collector, build_sources
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.settings import MonitorSettings
from stonks.platform_monitor.sources.base import ResourceSource
from stonks.platform_monitor.store import MAX_POINTS, HistoryStore


class Fixed(ResourceSource):
    key = "host"

    def every_seconds(self) -> float:
        return 10.0

    def collect(self, now: float) -> SourceReading:
        return SourceReading(source=self.key, measured_at=now, metrics={"host.cpu_pct": 5.0})


class Broken(ResourceSource):
    key = "gpu"

    def every_seconds(self) -> float:
        return 10.0

    def collect(self, now: float) -> SourceReading:
        raise RuntimeError("token=hunter2 leaked in a message")


class Hung(ResourceSource):
    key = "containers"

    def __init__(self, settings, release: threading.Event) -> None:
        super().__init__(settings)
        self.release = release

    def every_seconds(self) -> float:
        return 10.0

    def collect(self, now: float) -> SourceReading:
        self.release.wait(10)
        return SourceReading(source=self.key, measured_at=now)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _wait_for(predicate, seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met")


def test_a_raising_source_becomes_a_failed_reading_without_its_message(tmp_path):
    settings = MonitorSettings(home=tmp_path)
    collector = Collector(settings, [Fixed(settings), Broken(settings)])
    collector.run_sync()
    snap = collector.snapshot()
    assert snap.readings["host"].ok is True
    assert snap.readings["gpu"].ok is False
    assert snap.readings["gpu"].error == "RuntimeError"
    collector.stop()


def test_a_hung_source_times_out_while_the_others_keep_reading(tmp_path):
    settings = MonitorSettings(home=tmp_path, source_timeout_seconds=5)
    release = threading.Event()
    clock = Clock()
    collector = Collector(settings, [Fixed(settings), Hung(settings, release)], clock=clock)
    collector.run_pass()
    _wait_for(lambda: collector._inflight["host"][1].done())
    clock.now += 1
    collector.run_pass()
    assert collector.snapshot().readings["host"].ok
    assert "containers" not in collector.snapshot().readings
    clock.now += 10
    collector.run_pass()
    hung = collector.snapshot().readings["containers"]
    assert hung.ok is False
    assert hung.error == "timed out"
    assert collector.snapshot().heartbeat == clock.now
    release.set()
    collector.stop()


def test_history_is_written_at_its_own_interval(tmp_path):
    settings = MonitorSettings(home=tmp_path, history_every_seconds=60)
    clock = Clock()
    store = HistoryStore(settings.history_path, 7, 64)
    collector = Collector(settings, [Fixed(settings)], store, clock=clock)
    for _ in range(5):
        collector.run_sync()
        clock.now += 20
    points = store.series("host.cpu_pct", 0, clock.now)
    assert len(points) == 2  # at 1000 and 1060
    collector.stop()
    store.close()


def test_build_sources_takes_only_enabled_ones(tmp_path):
    settings = MonitorSettings(home=tmp_path, gpu="off")
    keys = {s.key for s in build_sources(settings)}
    assert keys == {"host"}  # no bridge, no deploy file, no logs, GPU off


# ---- store --------------------------------------------------------------------------------


def test_series_are_averaged_into_a_bounded_number_of_points(tmp_path):
    store = HistoryStore(tmp_path / "h.sqlite", 7, 64)
    for i in range(2000):
        store.write(float(i), {"a": float(i), "b": 1.0})
    points = store.series("a", 0, 2000)
    assert len(points) <= MAX_POINTS + 1
    assert points[0][1] < points[-1][1]
    assert store.keys() == ["a", "b"]
    store.close()


def test_samples_past_retention_are_pruned(tmp_path):
    store = HistoryStore(tmp_path / "h.sqlite", retention_days=1, max_mb=64)
    store.write(0.0, {"a": 1.0})
    store.write(100_000.0, {"a": 2.0})
    assert store.prune(100_000.0) == 1
    assert store.series("a", 0, 200_000) == [(100_000.0, 2.0)]
    store.close()


def test_the_history_file_is_trimmed_past_its_size_cap(tmp_path):
    store = HistoryStore(tmp_path / "h.sqlite", retention_days=30, max_mb=1)
    for i in range(400):
        store.write(float(i), {f"key.{n}": float(n) for n in range(100)})
    store.prune(400.0)
    assert store._size() <= 1024 * 1024
    remaining = store.series("key.1", 0, 400)
    assert remaining
    assert remaining[0][0] > 0  # the oldest went first
    store.close()


def test_nan_values_are_not_stored(tmp_path):
    store = HistoryStore(tmp_path / "h.sqlite", 7, 64)
    store.write(1.0, {"a": float("nan"), "b": 2.0})
    assert store.keys() == ["b"]
    store.close()
