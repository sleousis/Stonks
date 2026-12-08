"""PlatformService: the console's Platform tab (``platform.read``).

Reads the native monitor through a :class:`PlatformSource` and shapes it.
The overview never raises: a monitor that is not set up, silent or refusing
is an answer with ``reachable`` false and a plain sentence, so the tab and
the request stay up (P49). The overview is reused for ``cache_seconds``.
Log lines are redacted again here, on top of the monitor's own redaction.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from stonks.logging import get_logger
from stonks.platform_monitor.redact import redact
from stonks.platform_view.models import (
    PartState,
    PlatformContainer,
    PlatformDisk,
    PlatformGpu,
    PlatformHistoryView,
    PlatformHost,
    PlatformLogFile,
    PlatformLogsView,
    PlatformPart,
    PlatformProcess,
    PlatformView,
)
from stonks.platform_view.settings import MONITOR_TOKEN_ENV, PlatformSettings
from stonks.platform_view.source import (
    HttpPlatformSource,
    MonitorRefused,
    MonitorUnreachable,
    PlatformSource,
)

__all__ = ["MAX_HISTORY_HOURS", "MAX_LOG_LINES", "PlatformService", "build_platform_service"]

#: The monitor refuses shorter tokens, so the app does too.
MIN_TOKEN_LENGTH = 24

_log = get_logger("stonks.platform_view")

MAX_LOG_LINES = 500
MAX_HISTORY_HOURS = 24 * 7
MAX_POINTS = 120
SPARK_POINTS = 60
#: Metric keys the monitor writes: dotted lower-case words and dashes.
_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")
#: Log file labels, as the monitor's settings allow them.
_FILE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_HOST_SPARKS = ("host.cpu_pct", "host.ram_used_pct", "host.vm_rss_gb", "gpu.vram_used_pct")
_MAX_SPARK_KEYS = 24

NOT_SET_UP = (
    "The platform monitor is not connected. Set STONKS_MONITOR_TOKEN for the app"
    " (the same token the monitor uses), then restart."
)
UNREACHABLE = "The platform monitor does not answer. It may be stopped or starting."
_STATES: tuple[PartState, ...] = ("up", "degraded", "down", "off", "unknown")
REFUSED = "The platform monitor refused the app's token. Check that both use the same one."


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _state(value: Any) -> PartState | None:
    return value if value in _STATES else None


def _int(value: Any) -> int:
    number = _num(value)
    return int(number) if number is not None else 0


def _short_image(image: Any) -> str | None:
    """The digest or tag only: never the registry host or path."""
    if not isinstance(image, str) or not image:
        return None
    if "@sha256:" in image:
        return "sha256:" + image.split("@sha256:", 1)[1][:12]
    last = image.rsplit("/", 1)[-1]
    if ":" in last:
        return last.split(":", 1)[1][:16]
    return None


def downsample(points: Sequence[Sequence[float]], limit: int) -> list[tuple[float, float]]:
    """At most ``limit`` points, each the mean of its bucket (order kept)."""
    clean = [
        (float(p[0]), float(p[1]))
        for p in points
        if isinstance(p, list | tuple)
        and len(p) == 2
        and _num(p[0]) is not None
        and _num(p[1]) is not None
    ]
    if len(clean) <= limit:
        return clean
    size = len(clean) / limit
    out: list[tuple[float, float]] = []
    for i in range(limit):
        bucket = clean[int(i * size) : int((i + 1) * size)] or [clean[int(i * size)]]
        out.append((bucket[-1][0], sum(v for _, v in bucket) / len(bucket)))
    return out


class PlatformService:
    def __init__(
        self,
        *,
        settings: Callable[[], PlatformSettings],
        source: PlatformSource | None,
        clock: Callable[[], float] | None = None,
        secrets: tuple[str, ...] = (),
    ) -> None:
        self._settings = settings
        self._source = source
        self._clock = clock or time.time
        self._secrets = tuple(s for s in secrets if s)
        self._lock = threading.Lock()
        self._cached: tuple[float, PlatformView] | None = None

    # ---- overview --------------------------------------------------------------
    def overview(self) -> PlatformView:
        now = self._clock()
        ttl = self._settings().cache_seconds
        with self._lock:
            if self._cached is not None and now - self._cached[0] < ttl:
                return self._cached[1]
        view = self._read(now)
        if view.reachable:
            with self._lock:
                self._cached = (now, view)
        return view

    def _away(self, now: float, setup: Any, reason: str) -> PlatformView:
        return PlatformView(
            reachable=False,
            setup=setup,
            reason=reason,
            checked_at=datetime.fromtimestamp(now, tz=UTC),
        )

    def _read(self, now: float) -> PlatformView:
        if self._source is None:
            return self._away(now, "not_set_up", NOT_SET_UP)
        try:
            detail = self._source.detail()
        except MonitorRefused:
            return self._away(now, "refused", REFUSED)
        except MonitorUnreachable:
            return self._away(now, "unreachable", UNREACHABLE)
        except Exception:  # a bug in shaping must not take the tab down
            _log.exception("platform.detail_failed")
            return self._away(now, "unreachable", UNREACHABLE)
        try:
            return self._shape(detail, now)
        except Exception:
            _log.exception("platform.shape_failed")
            return self._away(now, "unreachable", UNREACHABLE)

    def _shape(self, detail: dict[str, Any], now: float) -> PlatformView:
        board = _dict(detail.get("board"))
        readings = _dict(detail.get("readings"))
        parts: list[PlatformPart] = []
        for key, comp in (board.get("components") or {}).items():
            if not isinstance(comp, dict):
                continue
            parts.append(
                PlatformPart(
                    key=str(key),
                    name=str(comp.get("name") or key),
                    state=_state(comp.get("state")) or "unknown",
                    message=str(comp.get("message") or ""),
                    reasons=[self._clean(str(r)) for r in comp.get("reasons") or []],
                    age_seconds=_num(comp.get("age_seconds")),
                )
            )
        overall = board.get("overall")
        services = self._services(readings.get("containers"))
        view = PlatformView(
            reachable=True,
            setup="ok",
            checked_at=datetime.fromtimestamp(now, tz=UTC),
            overall=_state(overall),
            updating=bool(board.get("updating")),
            parts=parts,
            host=self._host(readings.get("host"), now),
            gpus=self._gpus(readings.get("gpu")),
            clock_skew_seconds=self._skew(readings.get("clock")),
            services=services,
            log_files=self._log_files(readings.get("logs")),
        )
        view.sparks = self._sparks(services)
        return view

    @staticmethod
    def _ok(reading: Any) -> dict[str, Any] | None:
        if isinstance(reading, dict) and reading.get("ok") and reading.get("available", True):
            return reading
        return None

    def _host(self, reading: Any, now: float) -> PlatformHost | None:
        host = self._ok(reading)
        if host is None:
            return None
        m = _dict(host.get("metrics"))
        d = _dict(host.get("detail"))
        vm = _dict(d.get("vm"))
        disks = [
            PlatformDisk(
                key=str(x.get("key")),
                readable=bool(x.get("readable")),
                total_gb=_num(x.get("total_gb")),
                free_gb=_num(x.get("free_gb")),
                free_pct=_num(x.get("free_pct")),
            )
            for x in d.get("disks") or []
            if isinstance(x, dict) and x.get("key")
        ]
        processes = [
            PlatformProcess(
                name=str(p.get("name")),
                count=_int(p.get("count")),
                rss_mb=_num(p.get("rss_mb")) or 0,
            )
            for p in d.get("processes") or []
            if isinstance(p, dict) and p.get("name")
        ]
        watched = bool(vm.get("expected") or vm.get("found"))
        measured = _num(host.get("measured_at"))
        return PlatformHost(
            cpu_pct=_num(m.get("host.cpu_pct")),
            ram_total_gb=_num(m.get("host.ram_total_gb")),
            ram_available_gb=_num(m.get("host.ram_available_gb")),
            ram_used_pct=_num(m.get("host.ram_used_pct")),
            swap_used_gb=_num(m.get("host.swap_used_gb")),
            vm_running=bool(vm.get("found")) if watched else None,
            vm_rss_gb=_num(m.get("host.vm_rss_gb")),
            disks=disks,
            processes=processes,
            age_seconds=None if measured is None else round(max(now - measured, 0.0), 1),
        )

    def _gpus(self, reading: Any) -> list[PlatformGpu]:
        gpu = self._ok(reading)
        if gpu is None:
            return []
        return [
            PlatformGpu(**{k: _num(card.get(k)) for k in PlatformGpu.model_fields})
            for card in _dict(gpu.get("detail")).get("cards") or []
            if isinstance(card, dict)
        ]

    def _skew(self, reading: Any) -> float | None:
        clock = self._ok(reading)
        if clock is None:
            return None
        return _num(_dict(clock.get("metrics")).get("clock.skew_seconds"))

    def _services(self, reading: Any) -> list[PlatformContainer]:
        box = self._ok(reading)
        if box is None:
            return []
        rows: list[PlatformContainer] = []
        mb = 1024.0**2
        for r in _dict(box.get("detail")).get("services") or []:
            if not isinstance(r, dict) or not r.get("name"):
                continue
            mem = _num(r.get("mem_bytes"))
            limit = _num(r.get("mem_limit_bytes"))
            exit_code = _num(r.get("last_exit_code"))
            rows.append(
                PlatformContainer(
                    name=str(r["name"]),
                    service=str(r.get("service") or r["name"]),
                    state=str(r.get("state") or "unknown"),
                    health=str(r["health"]) if r.get("health") else None,
                    image_digest=_short_image(r.get("image")),
                    cpu_pct=_num(r.get("cpu_pct")),
                    mem_mb=None if mem is None else mem / mb,
                    mem_limit_mb=None if limit is None else limit / mb,
                    mem_pct=_num(r.get("mem_pct")),
                    net_rx_per_s=_num(r.get("net_rx_per_s")),
                    net_tx_per_s=_num(r.get("net_tx_per_s")),
                    blk_read_per_s=_num(r.get("blk_read_per_s")),
                    blk_write_per_s=_num(r.get("blk_write_per_s")),
                    restarts_24h=_int(r.get("restarts_24h")),
                    crashes_recent=_int(r.get("crashes_recent")),
                    ooms_recent=_int(r.get("ooms_recent")),
                    last_exit_code=None if exit_code is None else int(exit_code),
                )
            )
        return rows

    def _log_files(self, reading: Any) -> list[PlatformLogFile]:
        logs = self._ok(reading)
        if logs is None:
            return []
        return [
            PlatformLogFile(
                name=str(f.get("name")),
                readable=bool(f.get("readable")),
                errors=_int(f.get("errors")),
                warnings=_int(f.get("warnings")),
            )
            for f in _dict(logs.get("detail")).get("files") or []
            if isinstance(f, dict) and f.get("name")
        ]

    def _sparks(self, services: list[PlatformContainer]) -> dict[str, list[float]]:
        assert self._source is not None
        keys = list(_HOST_SPARKS)
        for row in services:
            keys += [f"containers.{row.name}.cpu_pct", f"containers.{row.name}.mem_pct"]
        hours = self._settings().spark_hours
        out: dict[str, list[float]] = {}
        for key in keys[:_MAX_SPARK_KEYS]:
            if not _KEY.match(key):
                continue
            try:
                points = self._source.history(key, hours)
            except (MonitorUnreachable, MonitorRefused):
                return out  # one slow read: skip the rest, keep the overview
            series = downsample(points, SPARK_POINTS)
            if series:
                out[key] = [round(v, 3) for _, v in series]
        return out

    # ---- history and logs ------------------------------------------------------
    def _need_source(self) -> PlatformSource:
        if self._source is None:
            raise MonitorUnreachable(NOT_SET_UP)
        return self._source

    def history(self, key: str, hours: float) -> PlatformHistoryView:
        if not _KEY.match(key or ""):
            raise ValueError("a metric key is letters, digits, dots, dashes and underscores")
        span = min(max(float(hours), 0.1), MAX_HISTORY_HOURS)
        points = self._need_source().history(key, span)
        return PlatformHistoryView(key=key, hours=span, points=downsample(points, MAX_POINTS))

    def logs(self, file: str, *, level: str | None, limit: int) -> PlatformLogsView:
        if not _FILE.match(file or ""):
            raise ValueError("a log file name is lower-case letters, digits, dashes")
        if level not in (None, "error", "warning"):
            raise ValueError("level is error or warning")
        capped = min(max(int(limit), 1), MAX_LOG_LINES)
        lines = self._need_source().logs(file, level, capped)
        return PlatformLogsView(
            file=file, level=level, lines=[self._clean(x) for x in lines[-capped:]]
        )

    def _clean(self, text: str) -> str:
        return redact(text, self._secrets)


def build_platform_service(
    settings: Callable[[], PlatformSettings], environ: dict[str, str] | None = None
) -> PlatformService:
    """The service over HTTP when ``STONKS_MONITOR_TOKEN`` is set (or its
    ``_FILE``, already loaded by :func:`stonks.env_secrets.load_env`), else
    one that says the monitor is not connected. Read once at start."""
    import os

    env = os.environ if environ is None else environ
    token = (env.get(MONITOR_TOKEN_ENV) or "").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        return PlatformService(settings=settings, source=None)
    first = settings()
    source = HttpPlatformSource(first.monitor_url, token, first.timeout_seconds)
    return PlatformService(settings=settings, source=source, secrets=(token,))
