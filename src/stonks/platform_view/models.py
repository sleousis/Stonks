"""The shapes of ``GET /api/platform``, ``/api/platform/history`` and
``/api/platform/logs``. Figures, states and redacted log text only: no
host paths, tokens, emails or chat ids."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.app.serialize import UtcDatetime

__all__ = [
    "PartState",
    "PlatformContainer",
    "PlatformDisk",
    "PlatformGpu",
    "PlatformHistoryView",
    "PlatformHost",
    "PlatformLogFile",
    "PlatformLogsView",
    "PlatformPart",
    "PlatformProcess",
    "PlatformSetup",
    "PlatformView",
]


class _View(BaseModel):
    """Every field is always sent, so the console's types need no fallbacks."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


PartState = Literal["up", "degraded", "down", "off", "unknown"]
#: ``ok``: the monitor answered. ``not_set_up``: no token in this app.
#: ``unreachable``: no answer. ``refused``: the token was refused.
PlatformSetup = Literal["ok", "not_set_up", "unreachable", "refused"]


class PlatformPart(_View):
    key: str
    name: str
    state: PartState
    message: str
    #: Why the part has its state (admin detail, never on the public page).
    reasons: list[str] = Field(default_factory=list)
    age_seconds: float | None = None


class PlatformDisk(_View):
    key: str
    readable: bool
    total_gb: float | None = None
    free_gb: float | None = None
    free_pct: float | None = None


class PlatformProcess(_View):
    name: str
    count: int
    rss_mb: float


class PlatformHost(_View):
    cpu_pct: float | None = None
    ram_total_gb: float | None = None
    ram_available_gb: float | None = None
    ram_used_pct: float | None = None
    swap_used_gb: float | None = None
    #: The WSL VM: ``None`` when not watched here.
    vm_running: bool | None = None
    vm_rss_gb: float | None = None
    disks: list[PlatformDisk] = Field(default_factory=list)
    processes: list[PlatformProcess] = Field(default_factory=list)
    age_seconds: float | None = None


class PlatformGpu(_View):
    util_pct: float | None = None
    vram_used_mb: float | None = None
    vram_total_mb: float | None = None
    temp_c: float | None = None
    power_w: float | None = None


class PlatformContainer(_View):
    name: str
    service: str
    state: str
    health: str | None = None
    #: The image digest, shortened (``sha256:abcdef123456``).
    image_digest: str | None = None
    cpu_pct: float | None = None
    mem_mb: float | None = None
    mem_limit_mb: float | None = None
    mem_pct: float | None = None
    net_rx_per_s: float | None = None
    net_tx_per_s: float | None = None
    blk_read_per_s: float | None = None
    blk_write_per_s: float | None = None
    restarts_24h: int = 0
    crashes_recent: int = 0
    ooms_recent: int = 0
    last_exit_code: int | None = None


class PlatformLogFile(_View):
    name: str
    readable: bool
    #: Error and warning lines in the monitor's window (5 minutes).
    errors: int = 0
    warnings: int = 0


class PlatformView(_View):
    reachable: bool
    setup: PlatformSetup
    #: A plain sentence when the monitor cannot be read.
    reason: str | None = None
    checked_at: UtcDatetime
    overall: PartState | None = None
    #: The auto deployer is in an updating phase.
    updating: bool = False
    parts: list[PlatformPart] = Field(default_factory=list)
    host: PlatformHost | None = None
    gpus: list[PlatformGpu] = Field(default_factory=list)
    #: VM clock minus Windows clock, seconds.
    clock_skew_seconds: float | None = None
    services: list[PlatformContainer] = Field(default_factory=list)
    log_files: list[PlatformLogFile] = Field(default_factory=list)
    #: Short history per metric key (oldest first), for sparklines.
    sparks: dict[str, list[float]] = Field(default_factory=dict)


class PlatformHistoryView(_View):
    key: str
    hours: float
    #: ``[epoch seconds, value]``, oldest first, at most 120 points.
    points: list[tuple[float, float]] = Field(default_factory=list)


class PlatformLogsView(_View):
    file: str
    level: Literal["error", "warning"] | None = None
    lines: list[str] = Field(default_factory=list)
