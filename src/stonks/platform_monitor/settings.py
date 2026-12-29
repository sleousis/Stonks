"""``stonks-monitor`` settings: a TOML file plus the token from the
environment (docs/monitoring.md).

The token never lives in TOML: it comes from ``STONKS_MONITOR_TOKEN`` in the
process environment, or from that one key of the env file named by
``env_file`` (no other key of that file is read).

Every alert level is a :class:`Threshold` with a trigger level, a clear level
and a hold time, so no rule is one-sided and a spike does not flip a state.
"""

from __future__ import annotations

import ipaddress
import os
import sys
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

__all__ = [
    "BRIDGE_TOKEN_ENV",
    "TOKEN_ENV",
    "LogFile",
    "MetricRule",
    "MonitorSettings",
    "Threshold",
    "Thresholds",
    "default_home",
    "load_settings",
    "read_token",
]

#: The environment variable that holds the monitor's bearer token.
TOKEN_ENV = "STONKS_MONITOR_TOKEN"
#: The token the monitor sends to ``monitor-bridge`` (when the bridge has
#: ``MONITOR_BRIDGE_TOKEN_FILE`` set; the same value).
BRIDGE_TOKEN_ENV = "STONKS_MONITOR_BRIDGE_TOKEN"

#: The smallest token accepted, so a placeholder never guards the board.
MIN_TOKEN_LENGTH = 24


def default_home() -> Path:
    """``%LOCALAPPDATA%\\StonksMonitor`` on Windows, else
    ``~/.local/state/stonks-monitor``. Never under the Stonks data folder."""
    local = os.environ.get("LOCALAPPDATA")
    if sys.platform == "win32" and local:
        return Path(local) / "StonksMonitor"
    return Path.home() / ".local" / "state" / "stonks-monitor"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Threshold(_Model):
    """One level of a rule: the state turns on once the value has been past
    ``trigger`` for ``hold_seconds``, and turns off once it is back past
    ``clear``. The rule's direction says which side "past" is."""

    trigger: float
    clear: float
    hold_seconds: float = Field(default=0.0, ge=0, le=86400)


class MetricRule(_Model):
    """A degraded level and an optional down level for one metric."""

    #: ``above``: high values are bad (CPU). ``below``: low values are bad
    #: (free disk).
    direction: Literal["above", "below"]
    degraded: Threshold | None = None
    down: Threshold | None = None

    @model_validator(mode="after")
    def _ordered(self) -> MetricRule:
        for level in (self.degraded, self.down):
            if level is None:
                continue
            if self.direction == "above" and not level.clear < level.trigger:
                raise ValueError("an 'above' rule needs clear < trigger")
            if self.direction == "below" and not level.clear > level.trigger:
                raise ValueError("a 'below' rule needs clear > trigger")
        if self.degraded is not None and self.down is not None:
            worse = (
                self.down.trigger > self.degraded.trigger
                if self.direction == "above"
                else self.down.trigger < self.degraded.trigger
            )
            if not worse:
                raise ValueError("the down trigger must be past the degraded trigger")
        return self


def _above(
    trigger: float, clear: float, hold: float, down: tuple[float, float, float] | None = None
) -> MetricRule:
    return MetricRule(
        direction="above",
        degraded=Threshold(trigger=trigger, clear=clear, hold_seconds=hold),
        down=None
        if down is None
        else Threshold(trigger=down[0], clear=down[1], hold_seconds=down[2]),
    )


def _below(
    trigger: float, clear: float, hold: float, down: tuple[float, float, float] | None = None
) -> MetricRule:
    return MetricRule(
        direction="below",
        degraded=Threshold(trigger=trigger, clear=clear, hold_seconds=hold),
        down=None
        if down is None
        else Threshold(trigger=down[0], clear=down[1], hold_seconds=down[2]),
    )


class Thresholds(_Model):
    """Defaults from the containers plan, section 5. The RAM levels are low
    on purpose: the owner PC sits near 2 GB free today, so calibrate them on
    a week of history before relying on them.

    A ``down`` level makes its part ``down`` on the board, and the status
    page sends a critical Telegram alert for a down Containers or Server
    resources part. So only disk and clock have a down level on resources:
    low host RAM is a warning (plan 5) until it is calibrated."""

    #: Free space of each watched disk, percent.
    disk_free_pct: MetricRule = Field(default_factory=lambda: _below(15, 17, 600, (10, 12, 300)))
    #: Host RAM available, GB.
    ram_available_gb: MetricRule = Field(default_factory=lambda: _below(1.0, 1.5, 600))
    #: Host CPU use, percent.
    cpu_pct: MetricRule = Field(default_factory=lambda: _above(95, 85, 900))
    #: VRAM used, percent of the card.
    vram_used_pct: MetricRule = Field(default_factory=lambda: _above(95, 90, 600))
    #: GPU temperature, degrees C.
    gpu_temp_c: MetricRule = Field(default_factory=lambda: _above(85, 80, 300, (95, 88, 60)))
    #: Absolute VM clock skew against Windows, seconds.
    clock_skew_seconds: MetricRule = Field(default_factory=lambda: _above(2, 1, 300, (30, 10, 120)))
    #: A container's RAM as a percent of its limit.
    container_mem_pct: MetricRule = Field(default_factory=lambda: _above(90, 80, 600))
    #: Error lines in one native log within ``log_window_seconds``. A
    #: warning only: it never changes a part.
    log_errors: MetricRule = Field(default_factory=lambda: _above(20, 5, 300))
    #: Hours until a disk reaches the free-disk down trigger at the rate of
    #: the last ``disk_trend_window_hours``. A warning only.
    disk_hours_to_floor: MetricRule = Field(default_factory=lambda: _below(72, 120, 1800))


class LogFile(_Model):
    """A native log file the monitor tails read only."""

    #: A short label for the console ("app", "gatus", "deployer").
    name: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    path: Path


class MonitorSettings(_Model):
    # ---- serving ---------------------------------------------------------------
    #: Loopback only, unless ``container_mode`` (a Linux compose service,
    #: where the port is published on the host's loopback instead).
    bind_host: str = "127.0.0.1"
    port: int = Field(default=8096, ge=1, le=65535)
    container_mode: bool = False
    #: The env file the token may come from (one key only).
    env_file: Path | None = None

    # ---- history ---------------------------------------------------------------
    home: Path = Field(default_factory=default_home)
    history_every_seconds: float = Field(default=60.0, ge=5, le=3600)
    retention_days: float = Field(default=7.0, gt=0, le=30)
    #: The history file is trimmed, oldest first, past this size.
    history_max_mb: float = Field(default=64.0, ge=1, le=1024)

    # ---- collection ------------------------------------------------------------
    tick_seconds: float = Field(default=5.0, gt=0, le=60)
    source_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    host_every_seconds: float = Field(default=15.0, ge=1, le=3600)
    gpu_every_seconds: float = Field(default=15.0, ge=1, le=3600)
    containers_every_seconds: float = Field(default=30.0, ge=1, le=3600)
    clock_every_seconds: float = Field(default=60.0, ge=1, le=3600)
    logs_every_seconds: float = Field(default=15.0, ge=1, le=3600)
    deploy_every_seconds: float = Field(default=30.0, ge=1, le=3600)
    #: The board shows the monitor down when no pass finished for this long.
    stale_after_seconds: float = Field(default=120.0, ge=10, le=3600)

    # ---- host ------------------------------------------------------------------
    #: Disks to watch (mount points or drive roots). Empty: the system disk.
    disks: list[str] = Field(default_factory=list, max_length=16)
    #: A watched disk that cannot be read warns the admins after this long.
    disk_missing_hold_seconds: float = Field(default=180.0, ge=0, le=3600)
    #: The WSL VM's process names on Windows.
    vm_process_names: list[str] = Field(default_factory=lambda: ["VmmemWSL", "vmmem"])
    #: Set once the stonks distro runs: a missing VM is then down.
    vm_expected: bool = False
    #: Native programs to report by name (``gatus``, ``ollama``).
    watch_processes: list[str] = Field(default_factory=list, max_length=32)
    #: The monitor's own memory above this shows Monitoring degraded.
    self_rss_cap_mb: float = Field(default=150.0, gt=0)

    # ---- AI model server -------------------------------------------------------
    #: The native model server's program name (``ollama``), or ``None``.
    model_server_process: str | None = Field(default=None, max_length=64)
    #: The model server's compose service (``model-server``), or ``None``.
    #: With either set, the part is down when neither runs.
    model_server_service: str | None = Field(default=None, max_length=64)

    # ---- GPU -------------------------------------------------------------------
    #: ``auto``: off when no NVIDIA driver is found. ``on``: missing is down.
    gpu: Literal["auto", "on", "off"] = "auto"

    # ---- containers ------------------------------------------------------------
    #: ``monitor-bridge``'s address. ``None``: no containers yet, part off.
    #: Its token, when it needs one, is ``STONKS_MONITOR_BRIDGE_TOKEN``.
    bridge_url: str | None = Field(default=None, pattern=r"^https?://\S+$")
    #: Only containers of this compose project count (not a rehearsal).
    compose_project: str | None = Field(default="stonks", max_length=64)
    #: Compose services that must run. A missing one is down.
    expected_services: list[str] = Field(default_factory=lambda: ["api"], max_length=64)
    container_down_hold_seconds: float = Field(default=180.0, ge=0, le=3600)
    #: This many restarts (exit 75 aside) within the window is a crash loop.
    restart_loop_count: int = Field(default=3, ge=1, le=100)
    restart_loop_window_seconds: float = Field(default=600.0, ge=60, le=86400)
    #: An OOM kill keeps the part down this long.
    oom_window_seconds: float = Field(default=600.0, ge=60, le=86400)

    # ---- logs ------------------------------------------------------------------
    log_files: list[LogFile] = Field(default_factory=list, max_length=16)
    log_tail_lines: int = Field(default=200, ge=10, le=2000)
    #: On first open only this much of the end of a file is read.
    log_initial_read_kb: int = Field(default=64, ge=1, le=4096)
    #: Counts cover this window.
    log_window_seconds: float = Field(default=300.0, ge=60, le=3600)

    # ---- alerts ----------------------------------------------------------------
    #: The disk trend is fitted over this much history ...
    disk_trend_window_hours: float = Field(default=24.0, ge=1, le=168)
    #: ... once it spans at least this much (a fresh install stays quiet).
    disk_trend_min_hours: float = Field(default=6.0, ge=0.5, le=168)
    #: How often the trend is refitted from the history file.
    disk_trend_every_seconds: float = Field(default=600.0, ge=30, le=86400)

    # ---- deploys ---------------------------------------------------------------
    #: The auto deployer's ``state.json``. ``None``: no deployer.
    deploy_state_path: Path | None = None
    #: A deploy phase older than this no longer counts as "updating".
    deploy_state_fresh_seconds: float = Field(default=900.0, ge=30, le=86400)
    #: A deployer that stopped reporting warns the admins after this long: a
    #: PC that just woke up shows an old state file for a moment.
    deploy_silent_hold_seconds: float = Field(default=180.0, ge=0, le=3600)

    # ---- tailnet fallback page ------------------------------------------------
    #: Tailnet logins (``Tailscale-User-Login``, as ``tailscale serve`` sets
    #: it) that may read ``/page`` while the app is down. Empty: the page is
    #: off. Publish it with ``tailscale serve`` only, never Funnel.
    fallback_logins: list[str] = Field(default_factory=list, max_length=32)
    #: The page reloads itself this often (no script).
    fallback_refresh_seconds: int = Field(default=30, ge=5, le=3600)

    thresholds: Thresholds = Field(default_factory=Thresholds)

    @field_validator("fallback_logins")
    @classmethod
    def _logins(cls, value: list[str]) -> list[str]:
        return [v.strip().lower() for v in value if v.strip()]

    @field_validator("bind_host")
    @classmethod
    def _host_text(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _loopback_only(self) -> MonitorSettings:
        if not self.container_mode and not _is_loopback(self.bind_host):
            raise ValueError(
                "bind_host must be a loopback address: anything on the board is"
                " for this machine only (set container_mode in a container)"
            )
        return self

    @property
    def history_path(self) -> Path:
        return self.home / "data" / "history.sqlite"


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def load_settings(path: Path | None) -> MonitorSettings:
    """Settings from a TOML file (missing file: defaults)."""
    if path is None or not path.exists():
        return MonitorSettings()
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    return MonitorSettings.model_validate(data)


def read_token(
    settings: MonitorSettings, environ: dict[str, str] | None = None, name: str = TOKEN_ENV
) -> str | None:
    """A bearer token (``name``), from the environment or that one key of
    the env file. ``None`` when unset or too short to be a real token."""
    env = os.environ if environ is None else environ
    token = env.get(name, "").strip()
    if not token and settings.env_file is not None:
        token = _read_env_key(settings.env_file, name) or ""
    if len(token) < MIN_TOKEN_LENGTH:
        return None
    return token


def _read_env_key(path: Path, key: str) -> str | None:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        name, sep, value = line.partition("=")
        if not sep or name.strip() != key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        return value
    return None
