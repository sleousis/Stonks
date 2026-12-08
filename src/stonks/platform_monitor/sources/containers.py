"""The containers, read from ``monitor-bridge`` (``stonks.ops.monitor_bridge``).

The bridge serves the container list with health and event counts
(``GET /containers``) and per-container stats (``GET /stats``), never
``docker inspect`` and never an environment. With no ``bridge_url`` set (no
Docker yet) this source is off.

The bridge counts starts, exits and OOM kills since it started. This source
turns those counters into events with times, by the increase between two
reads, so it can say "3 crashes in 10 minutes". An exit whose last exit
code is 0 or 75 (a drained restart, auto-deploy) is never a crash.
"""

from __future__ import annotations

from collections import deque
from typing import Any

from stonks.platform_monitor.fetch import get_json
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.settings import BRIDGE_TOKEN_ENV, read_token
from stonks.platform_monitor.sources.base import ResourceSource

__all__ = ["DRAINED_EXIT", "ContainersSource"]

#: The exit code of a drained restart (auto-deploy): never a crash.
DRAINED_EXIT = 75
_CLEAN_EXITS = (0, DRAINED_EXIT)
_KEEP_SECONDS = 86400.0
_RATES = {
    "net_rx_bytes": "net_rx_per_s",
    "net_tx_bytes": "net_tx_per_s",
    "block_read_bytes": "blk_read_per_s",
    "block_write_bytes": "blk_write_per_s",
}


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


class _Counts:
    """One container's counters and the dated increases seen so far."""

    def __init__(self) -> None:
        self.last: dict[str, int] | None = None
        #: ``(ts, kind, n)`` with kind ``start``, ``crash``, ``exit`` or ``oom``.
        self.events: deque[tuple[float, str, int]] = deque(maxlen=2000)

    def feed(self, counts: dict[str, Any], now: float) -> None:
        current = {k: int(counts.get(k) or 0) for k in ("starts", "exits", "oom_kills")}
        last, self.last = self.last, current
        if last is None or any(current[k] < last[k] for k in current):
            return  # first read, or the bridge restarted and its counters reset
        if (n := current["starts"] - last["starts"]) > 0:
            self.events.append((now, "start", n))
        if (n := current["exits"] - last["exits"]) > 0:
            clean = counts.get("last_exit_code") in _CLEAN_EXITS
            self.events.append((now, "exit" if clean else "crash", n))
        if (n := current["oom_kills"] - last["oom_kills"]) > 0:
            self.events.append((now, "oom", n))
        while self.events and self.events[0][0] < now - _KEEP_SECONDS:
            self.events.popleft()

    def count(self, kind: str, since: float) -> int:
        return sum(n for ts, k, n in self.events if k == kind and ts >= since)


class ContainersSource(ResourceSource):
    key = "containers"

    def __init__(self, settings: Any, get: Any = None, token: str | None = None) -> None:
        super().__init__(settings)
        self.get = get or get_json
        if token is None:
            token = read_token(settings, name=BRIDGE_TOKEN_ENV)
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._counts: dict[str, _Counts] = {}
        self._last_io: dict[str, tuple[float, dict[str, float]]] = {}

    @classmethod
    def enabled(cls, settings: Any) -> bool:
        return settings.bridge_url is not None

    def every_seconds(self) -> float:
        return self.settings.containers_every_seconds

    def _fetch(self, path: str) -> Any:
        url = str(self.settings.bridge_url).rstrip("/") + path
        return self.get(url, self.settings.source_timeout_seconds, self.headers)

    def collect(self, now: float) -> SourceReading:
        try:
            listing = self._fetch("/containers")
            stats_body = self._fetch("/stats")
        except (OSError, ValueError) as exc:
            return SourceReading(
                source=self.key, measured_at=now, ok=False, error=type(exc).__name__
            )
        if not isinstance(listing, dict) or not isinstance(listing.get("containers"), list):
            return SourceReading(source=self.key, measured_at=now, ok=False, error="bad answer")
        project = self.settings.compose_project
        raw_events = listing.get("events")
        events: dict[str, Any] = raw_events if isinstance(raw_events, dict) else {}
        stats_rows = stats_body.get("stats") if isinstance(stats_body, dict) else None
        stats = {
            str(r.get("name")): r
            for r in (stats_rows or [])
            if isinstance(r, dict) and r.get("name")
        }
        s = self.settings
        loop_since = now - s.restart_loop_window_seconds
        oom_since = now - s.oom_window_seconds
        metrics: dict[str, float] = {}
        rows: list[dict[str, Any]] = []
        for raw in listing["containers"]:
            if not isinstance(raw, dict) or not raw.get("service") or not raw.get("name"):
                continue
            if project and raw.get("project") != project:
                continue
            name, service = str(raw["name"]), str(raw["service"])
            counts = self._counts.setdefault(name, _Counts())
            ev = events.get(name)
            if isinstance(ev, dict):
                counts.feed(ev, now)
            st = stats.get(name, {})
            row: dict[str, Any] = {
                "name": name,
                "service": service,
                "state": str(raw.get("state") or "unknown"),
                "health": raw.get("health"),
                "image": raw.get("image"),
                "cpu_pct": _float(st.get("cpu_pct")),
                "mem_bytes": _float(st.get("mem_bytes")),
                "mem_limit_bytes": _float(st.get("mem_limit_bytes")),
                "mem_pct": _float(st.get("mem_pct")),
                "pids": _float(st.get("pids")),
                "last_exit_code": ev.get("last_exit_code") if isinstance(ev, dict) else None,
                "crashes_recent": counts.count("crash", loop_since),
                "ooms_recent": counts.count("oom", oom_since),
                "restarts_24h": counts.count("start", now - _KEEP_SECONDS),
            }
            self._rates(name, st, row, now)
            rows.append(row)
            prefix = f"containers.{name}"
            metrics[f"{prefix}.running"] = 1.0 if row["state"] == "running" else 0.0
            for key in ("cpu_pct", "mem_pct", *_RATES.values()):
                value = row.get(key)
                if value is not None:
                    metrics[f"{prefix}.{key}"] = float(value)
            if row["mem_bytes"] is not None:
                metrics[f"{prefix}.mem_mb"] = row["mem_bytes"] / (1024**2)
        metrics["containers.count"] = float(len(rows))
        detail = {"services": rows, "expected": list(s.expected_services)}
        return SourceReading(source=self.key, measured_at=now, metrics=metrics, detail=detail)

    def _rates(self, name: str, stats: dict[str, Any], row: dict[str, Any], now: float) -> None:
        counters = {k: v for k in _RATES if (v := _float(stats.get(k))) is not None}
        previous = self._last_io.get(name)
        self._last_io[name] = (now, counters)
        if previous is None:
            return
        then, old = previous
        span = now - then
        if span <= 0:
            return
        for key, value in counters.items():
            if key in old and value >= old[key]:
                row[_RATES[key]] = (value - old[key]) / span
