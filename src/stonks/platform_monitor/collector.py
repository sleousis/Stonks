"""The collector: runs every enabled source on its own interval in a small
thread pool, so one slow or hung source never delays the others, keeps the
latest reading of each, judges the parts and writes the history."""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from stonks.platform_monitor.alerts import AlertBook, hours_to_floor
from stonks.platform_monitor.board import (
    Assessor,
    PartView,
    board_json,
    is_updating,
    monitoring_part,
)
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.redact import redact
from stonks.platform_monitor.settings import MonitorSettings
from stonks.platform_monitor.sources import ResourceSource, discover_sources
from stonks.platform_monitor.store import HistoryStore

__all__ = ["Collector", "Snapshot", "build_sources"]

log = logging.getLogger("stonks.platform_monitor.collector")

PRUNE_EVERY_SECONDS = 3600.0


def build_sources(settings: MonitorSettings) -> list[ResourceSource]:
    """One instance of every discovered source that is enabled here."""
    return [cls(settings) for cls in discover_sources().values() if cls.enabled(settings)]


@dataclass(frozen=True)
class Snapshot:
    readings: dict[str, SourceReading]
    parts: dict[str, PartView]
    heartbeat: float | None
    enabled: list[str]


class Collector:
    def __init__(
        self,
        settings: MonitorSettings,
        sources: list[ResourceSource],
        store: HistoryStore | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.sources = {s.key: s for s in sources}
        self.store = store
        self.clock = clock
        self.assessor = Assessor(settings)
        self.alerts = AlertBook()
        self._disk_hours: dict[str, float] = {}
        self._last_trend = float("-inf")
        self._lock = threading.Lock()
        self._latest: dict[str, SourceReading] = {}
        self._parts: dict[str, PartView] = {}
        self._heartbeat: float | None = None
        self._due: dict[str, float] = dict.fromkeys(self.sources, 0.0)
        self._inflight: dict[str, tuple[float, Future[SourceReading]]] = {}
        self._pool = ThreadPoolExecutor(
            max_workers=max(len(self.sources), 1), thread_name_prefix="monitor-source"
        )
        self._last_history = 0.0
        self._last_prune = 0.0
        self._stop = threading.Event()

    # ---- one pass ------------------------------------------------------------------
    def run_sync(self) -> None:
        """Read every source now, in this thread (``once`` and tests)."""
        for key, source in self.sources.items():
            self._accept(key, self._safe_collect(source, self.clock()))
        self._finish(self.clock())

    def run_pass(self) -> None:
        """Start due sources, harvest finished ones, then judge and record."""
        now = self.clock()
        timeout = self.settings.source_timeout_seconds
        for key, source in self.sources.items():
            started_future = self._inflight.get(key)
            if started_future is not None:
                started, future = started_future
                if future.done():
                    del self._inflight[key]
                    self._accept(key, future.result())
                elif now - started > timeout:
                    # Leave it running (a thread cannot be killed) and say so.
                    self._accept(
                        key,
                        SourceReading(source=key, measured_at=now, ok=False, error="timed out"),
                    )
                    continue
                else:
                    continue
            if now >= self._due[key]:
                self._due[key] = now + source.every_seconds()
                self._inflight[key] = (now, self._pool.submit(self._safe_collect, source, now))
        self._finish(now)

    def _safe_collect(self, source: ResourceSource, now: float) -> SourceReading:
        try:
            return source.collect(now)
        except Exception as exc:
            return SourceReading(
                source=source.key, measured_at=now, ok=False, error=redact(type(exc).__name__)
            )

    def _accept(self, key: str, reading: SourceReading) -> None:
        with self._lock:
            self._latest[key] = reading

    def _finish(self, now: float) -> None:
        with self._lock:
            latest = dict(self._latest)
        self._refit_trend(latest, now)
        parts = self.assessor.assess(latest, now, self._disk_hours)
        with self._lock:
            self._parts = parts
            self.alerts.update(self.assessor.flags, now)
            self._heartbeat = now
        if self.store is None:
            return
        if now - self._last_history >= self.settings.history_every_seconds:
            self._last_history = now
            merged: dict[str, float] = {}
            for reading in latest.values():
                if reading.ok:
                    merged.update(reading.metrics)
            self.store.write(now, merged)
        if now - self._last_prune >= PRUNE_EVERY_SECONDS:
            self._last_prune = now
            self.store.prune(now)

    def _refit_trend(self, latest: dict[str, SourceReading], now: float) -> None:
        """Hours left per watched disk, refitted from the history now and
        then (the disk trend warning)."""
        s = self.settings
        if self.store is None or now - self._last_trend < s.disk_trend_every_seconds:
            return
        self._last_trend = now
        host = latest.get("host")
        if host is None:
            return
        floor_rule = s.thresholds.disk_free_pct.down or s.thresholds.disk_free_pct.degraded
        if floor_rule is None:
            return
        hours: dict[str, float] = {}
        for name in host.metrics:
            if not (name.startswith("host.disk.") and name.endswith(".free_pct")):
                continue
            try:
                points = self.store.series(name, now - s.disk_trend_window_hours * 3600, now)
            except Exception:
                log.exception("disk trend read failed")
                continue
            left = hours_to_floor(points, floor_rule.trigger, s.disk_trend_min_hours * 3600)
            if left is not None:
                hours[name.split(".")[2]] = left
        self._disk_hours = hours

    # ---- reading the state -----------------------------------------------------------
    def snapshot(self) -> Snapshot:
        with self._lock:
            return Snapshot(
                readings=dict(self._latest),
                parts=dict(self._parts),
                heartbeat=self._heartbeat,
                enabled=list(self.sources),
            )

    def parts_now(self) -> dict[str, PartView]:
        """Every part, the monitor's own judged at this moment."""
        snap = self.snapshot()
        parts = dict(snap.parts)
        for key in ("containers", "resources", "model_server", "updates"):
            parts.setdefault(key, PartView("unknown", None))
        parts["monitoring"] = monitoring_part(
            self.settings, snap.readings, snap.enabled, snap.heartbeat, self.clock()
        )
        return parts

    def updating(self) -> bool:
        return is_updating(self.snapshot().readings)

    def alerts_json(self) -> dict[str, Any]:
        """Active and recently cleared alerts, as served on ``/alerts``
        (token only: subjects name disks, services and log files)."""
        with self._lock:
            return self.alerts.to_json(self.clock(), is_updating(self._latest))

    def board(self) -> dict[str, Any]:
        """The public-safe board as served on ``/board``."""
        return board_json(self.parts_now(), self.clock(), self.updating())

    # ---- the loop ----------------------------------------------------------------------
    def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_pass()
            except Exception:
                # The watcher must outlive any one bad pass.
                log.exception("monitor pass failed")
            self._stop.wait(self.settings.tick_seconds)

    def stop(self) -> None:
        self._stop.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        for source in self.sources.values():
            with contextlib.suppress(Exception):
                source.close()
