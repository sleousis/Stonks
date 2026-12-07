"""The containers, read from ``monitor-bridge`` (``GET /containers``).

The bridge serves only the container list, stats, health and lifecycle
events: never ``docker inspect`` and never an environment (see
``bridge.py``). With no ``bridge_url`` set (no Docker yet) the part is off.
"""

from __future__ import annotations

from typing import Any

from stonks.platform_monitor.fetch import get_json
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.sources.base import ResourceSource

__all__ = ["ContainersSource"]

#: The exit code of a drained restart (auto-deploy): never a crash.
DRAINED_EXIT = 75

_COUNTERS = ("net_rx_bytes", "net_tx_bytes", "blk_read_bytes", "blk_write_bytes")


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class ContainersSource(ResourceSource):
    key = "containers"

    def __init__(self, settings: Any, get: Any = None) -> None:
        super().__init__(settings)
        self.get = get or get_json
        self._last: dict[str, tuple[float, dict[str, float]]] = {}

    @classmethod
    def enabled(cls, settings: Any) -> bool:
        return settings.bridge_url is not None

    def every_seconds(self) -> float:
        return self.settings.containers_every_seconds

    def collect(self, now: float) -> SourceReading:
        url = str(self.settings.bridge_url).rstrip("/") + "/containers"
        try:
            body = self.get(url, self.settings.source_timeout_seconds)
        except (OSError, ValueError) as exc:
            return SourceReading(
                source=self.key, measured_at=now, ok=False, error=type(exc).__name__
            )
        if not isinstance(body, dict) or not isinstance(body.get("containers"), list):
            return SourceReading(source=self.key, measured_at=now, ok=False, error="bad answer")

        events = [e for e in body.get("events") or [] if isinstance(e, dict)]
        loop_since = now - self.settings.restart_loop_window_seconds
        oom_since = now - self.settings.oom_window_seconds
        metrics: dict[str, float] = {}
        services: list[dict[str, Any]] = []
        for raw in body["containers"]:
            if not isinstance(raw, dict) or not raw.get("service"):
                continue
            service = str(raw["service"])
            row: dict[str, Any] = {
                "service": service,
                "state": str(raw.get("state") or "unknown"),
                "health": raw.get("health"),
                "image": raw.get("image"),
                "uptime_seconds": _float(raw.get("uptime_seconds")),
                "exit_code": raw.get("exit_code"),
            }
            for name in ("cpu_pct", "mem_bytes", "mem_limit_bytes", "pids", *_COUNTERS):
                row[name] = _float(raw.get(name))
            mem, limit = row["mem_bytes"], row["mem_limit_bytes"]
            row["mem_pct"] = 100.0 * mem / limit if mem is not None and limit else None
            mine = [e for e in events if e.get("service") == service]
            row["crashes_recent"] = sum(
                1
                for e in mine
                if e.get("kind") == "die"
                and (_float(e.get("at")) or 0) >= loop_since
                and e.get("exit_code") not in (0, DRAINED_EXIT)
            )
            row["ooms_recent"] = sum(
                1
                for e in mine
                if e.get("kind") == "oom" and (_float(e.get("at")) or 0) >= oom_since
            )
            row["restarts_24h"] = sum(
                1
                for e in mine
                if e.get("kind") == "start" and (_float(e.get("at")) or 0) >= now - 86400
            )
            self._rates(service, row, now)
            services.append(row)
            prefix = f"containers.{service}"
            metrics[f"{prefix}.running"] = 1.0 if row["state"] == "running" else 0.0
            for name in (
                "cpu_pct",
                "mem_pct",
                "net_rx_per_s",
                "net_tx_per_s",
                "blk_read_per_s",
                "blk_write_per_s",
            ):
                value = row.get(name)
                if value is not None:
                    metrics[f"{prefix}.{name}"] = float(value)
            if mem is not None:
                metrics[f"{prefix}.mem_mb"] = mem / (1024**2)
        metrics["containers.count"] = float(len(services))
        detail = {"services": services, "expected": list(self.settings.expected_services)}
        return SourceReading(source=self.key, measured_at=now, metrics=metrics, detail=detail)

    def _rates(self, service: str, row: dict[str, Any], now: float) -> None:
        counters = {n: row[n] for n in _COUNTERS if row.get(n) is not None}
        previous = self._last.get(service)
        self._last[service] = (now, counters)
        if previous is None:
            return
        then, old = previous
        span = now - then
        if span <= 0:
            return
        for name, value in counters.items():
            if name in old and value >= old[name]:
                row[name.replace("_bytes", "_per_s")] = (value - old[name]) / span
