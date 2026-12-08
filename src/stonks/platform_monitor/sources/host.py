"""The host: CPU, RAM, disks, the WSL VM process and named native programs
(psutil). Needs no admin: a process psutil may not read counts as unread,
never as a failure."""

from __future__ import annotations

import contextlib
import os
import sys
from typing import Any

from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.sources.base import ResourceSource

__all__ = ["HostSource", "system_disk"]

GB = 1024**3
MB = 1024**2


def system_disk() -> str:
    if sys.platform == "win32":
        return os.environ.get("SYSTEMDRIVE", "C:") + "\\"
    return "/"


def _disk_key(path: str) -> str:
    """A metric-safe label: ``C:\\`` -> ``c``, ``/srv/stonks`` -> ``srv_stonks``."""
    text = path.strip().rstrip("\\/").replace(":", "")
    text = "".join(ch.lower() if ch.isalnum() else "_" for ch in text).strip("_")
    return text or "root"


class HostSource(ResourceSource):
    key = "host"

    def __init__(self, settings: Any, ps: Any = None) -> None:
        super().__init__(settings)
        if ps is None:
            import psutil

            ps = psutil
        self.ps = ps
        self._self = ps.Process()
        # The first cpu_percent call has no baseline and returns 0, so the
        # first reading waits a moment for one.
        self._first = True

    def every_seconds(self) -> float:
        return self.settings.host_every_seconds

    def collect(self, now: float) -> SourceReading:
        ps = self.ps
        metrics: dict[str, float] = {}
        detail: dict[str, Any] = {}

        interval = 0.5 if self._first else None
        self._first = False
        metrics["host.cpu_pct"] = float(ps.cpu_percent(interval=interval))
        mem = ps.virtual_memory()
        metrics["host.ram_total_gb"] = mem.total / GB
        metrics["host.ram_available_gb"] = mem.available / GB
        metrics["host.ram_used_pct"] = float(mem.percent)
        try:
            swap = ps.swap_memory()
            metrics["host.swap_used_gb"] = swap.used / GB
        except (OSError, RuntimeError):
            pass

        disks: list[dict[str, Any]] = []
        for path in self.settings.disks or [system_disk()]:
            label = _disk_key(path)
            try:
                usage = ps.disk_usage(path)
            except OSError:
                disks.append({"key": label, "path": path, "readable": False})
                continue
            free_pct = 100.0 * usage.free / usage.total if usage.total else 0.0
            metrics[f"host.disk.{label}.free_pct"] = free_pct
            metrics[f"host.disk.{label}.free_gb"] = usage.free / GB
            disks.append(
                {
                    "key": label,
                    "path": path,
                    "readable": True,
                    "total_gb": round(usage.total / GB, 2),
                    "free_gb": round(usage.free / GB, 2),
                    "free_pct": round(free_pct, 2),
                }
            )
        detail["disks"] = disks

        vm_names = {n.lower() for n in self.settings.vm_process_names}
        vm_names |= {f"{n}.exe" for n in vm_names}
        names = list(self.settings.watch_processes)
        model = self.settings.model_server_process
        if model and model not in names:
            names.append(model)
        watch = {n.lower(): n for n in names}
        vm_rss: float | None = None
        vm_found = False
        vm_unreadable = False
        found: dict[str, dict[str, Any]] = {}
        for proc in ps.process_iter(["name", "memory_info"]):
            info = getattr(proc, "info", {}) or {}
            name = str(info.get("name") or "")
            low = name.lower()
            stem = low.removesuffix(".exe")
            mem_info = info.get("memory_info")
            rss = getattr(mem_info, "rss", None) if mem_info is not None else None
            if low in vm_names:
                vm_found = True
                if rss is None:
                    vm_unreadable = True
                else:
                    vm_rss = (vm_rss or 0.0) + rss
            if stem in watch:
                entry = found.setdefault(
                    watch[stem], {"name": watch[stem], "count": 0, "rss_mb": 0.0}
                )
                entry["count"] += 1
                if rss is not None:
                    entry["rss_mb"] = round(entry["rss_mb"] + rss / MB, 1)
        detail["vm"] = {
            "found": vm_found,
            "readable": vm_found and not vm_unreadable,
            "expected": self.settings.vm_expected,
        }
        metrics["host.vm_running"] = 1.0 if vm_found else 0.0
        if vm_rss is not None:
            metrics["host.vm_rss_gb"] = vm_rss / GB
        detail["processes"] = [
            found.get(name, {"name": name, "count": 0, "rss_mb": 0.0}) for name in names
        ]
        with contextlib.suppress(OSError, RuntimeError):
            metrics["host.monitor_rss_mb"] = self._self.memory_info().rss / MB
        detail["platform"] = sys.platform
        return SourceReading(source=self.key, measured_at=now, metrics=metrics, detail=detail)
