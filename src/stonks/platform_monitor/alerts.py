"""Platform alerts: which conditions are critical and which are warnings,
when each one started and when it cleared (containers plan section 5,
docs/monitoring.md "Alerts").

The :class:`~stonks.platform_monitor.board.Assessor` raises a :class:`Flag`
for every condition it finds after its hold time. :class:`AlertBook` turns
the flags of successive passes into alerts with a start time, and keeps the
ones that cleared for a day, so a reader that polls every few minutes sees
both edges.

Two routes out, so an alert still arrives when the app is dead:

- **critical**: exactly the conditions that turn the Containers or Server
  resources part ``down`` on the board. Gatus alerts on those parts through
  Telegram, with no app in the path.
- **warning**: the app's ``platform_alerts`` job reads ``/alerts`` and
  sends them to admins through its notify routing.

Deploy-aware: while the deployer is updating, a container that is gone,
restarting or not answering raises nothing (the board shows "updating"),
and the app job sends nothing new.

Titles and sentences are fixed per kind. The only variable text is a
subject from the monitor's own settings (a disk label, a compose service,
a log file name), never a host, a path, a figure from a log or an error.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

__all__ = ["CATALOGUE", "AlertBook", "AlertLevel", "Flag", "alert_key", "hours_to_floor"]

AlertLevel = Literal["critical", "warning"]

#: Cleared alerts stay listed this long, so a poller sees the clear edge.
CLEARED_KEEP_SECONDS = 24 * 3600.0
#: At most this many cleared alerts are kept (oldest go first).
CLEARED_MAX = 200
#: "Never" for a disk that is not filling up.
NEVER_HOURS = 1e9


@dataclass(frozen=True)
class _Kind:
    level: AlertLevel
    title: str
    body: str


#: Every alert the monitor can raise. ``{subject}`` is a label from the
#: monitor's settings (disk, service, log file); kinds without it ignore it.
CATALOGUE: dict[str, _Kind] = {
    # ---- critical (Gatus, through the board) ------------------------------------
    "container_down": _Kind(
        "critical",
        "A Stonks service is down",
        "The {subject} service has no running, healthy container.",
    ),
    "crash_loop": _Kind(
        "critical",
        "A Stonks service keeps restarting",
        "The {subject} container crashed several times in a few minutes.",
    ),
    "oom_kill": _Kind(
        "critical",
        "A Stonks service ran out of memory",
        "The {subject} container was stopped for using too much memory.",
    ),
    "bridge_silent": _Kind(
        "critical",
        "The containers cannot be read",
        "The container bridge does not answer, so nobody can see the services.",
    ),
    "vm_gone": _Kind(
        "critical",
        "The Linux VM is not running",
        "The WSL VM that runs the containers has stopped.",
    ),
    "disk_full": _Kind(
        "critical",
        "A disk is nearly full",
        "Disk {subject} has less than a tenth of its space free.",
    ),
    "clock_wrong": _Kind(
        "critical",
        "The server clock is wrong",
        "The Linux VM clock is more than 30 seconds away from Windows time.",
    ),
    # ---- warnings (app notify routing to admins) ----------------------------------
    "host_ram_low": _Kind(
        "warning",
        "The server is low on memory",
        "Little memory has been free on this PC for several minutes.",
    ),
    "container_memory": _Kind(
        "warning",
        "A service is near its memory limit",
        "The {subject} container is using most of its memory limit.",
    ),
    "disk_low": _Kind(
        "warning",
        "A disk is filling up",
        "Disk {subject} has less than 15 percent free.",
    ),
    "disk_trend": _Kind(
        "warning",
        "A disk will fill up soon",
        "At today's rate disk {subject} reaches 10 percent free within three days.",
    ),
    "disk_missing": _Kind(
        "warning",
        "A disk is missing",
        "Disk {subject} cannot be read. Check that it is connected and switched on.",
    ),
    "deployer_silent": _Kind(
        "warning",
        "Updates have stopped",
        "The program that installs updates has stopped reporting, so no update goes in.",
    ),
    "vram_high": _Kind(
        "warning",
        "The graphics card memory is nearly full",
        "The model server may fail to load a model.",
    ),
    "gpu_hot": _Kind(
        "warning",
        "The graphics card is running hot",
        "The graphics card has been hot for several minutes.",
    ),
    "error_spike": _Kind(
        "warning",
        "Many errors in a log",
        "The {subject} log shows many errors in the last few minutes.",
    ),
    "clock_skew": _Kind(
        "warning",
        "The server clock is drifting",
        "The Linux VM clock is a few seconds away from Windows time.",
    ),
}


@dataclass(frozen=True)
class Flag:
    """One condition found in one pass."""

    kind: str
    subject: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in CATALOGUE:
            raise ValueError(f"unknown alert kind {self.kind!r}")

    @property
    def key(self) -> str:
        return alert_key(self.kind, self.subject)

    @property
    def level(self) -> AlertLevel:
        return CATALOGUE[self.kind].level


def alert_key(kind: str, subject: str | None) -> str:
    return kind if not subject else f"{kind}:{subject}"


@dataclass
class _Alert:
    flag: Flag
    since: float
    cleared_at: float | None = None

    def to_json(self) -> dict[str, Any]:
        kind = CATALOGUE[self.flag.kind]
        subject = self.flag.subject or ""
        out: dict[str, Any] = {
            "key": self.flag.key,
            "kind": self.flag.kind,
            "subject": self.flag.subject,
            "level": kind.level,
            "title": kind.title,
            "body": kind.body.format(subject=subject).replace("  ", " "),
            "since": _iso(self.since),
        }
        if self.cleared_at is not None:
            out["cleared_at"] = _iso(self.cleared_at)
        return out


class AlertBook:
    """Alerts with their start and clear times, fed one set of flags per
    pass. A flag present in a pass is active; absent, it clears."""

    def __init__(self) -> None:
        self._active: dict[str, _Alert] = {}
        self._cleared: list[_Alert] = []

    def update(self, flags: list[Flag] | set[Flag], now: float) -> None:
        seen = {f.key: f for f in flags}
        for key, flag in seen.items():
            if key not in self._active:
                self._active[key] = _Alert(flag, since=now)
        for key in [k for k in self._active if k not in seen]:
            alert = self._active.pop(key)
            alert.cleared_at = now
            self._cleared.append(alert)
        cutoff = now - CLEARED_KEEP_SECONDS
        self._cleared = [a for a in self._cleared if (a.cleared_at or 0) >= cutoff][-CLEARED_MAX:]

    def active(self) -> list[dict[str, Any]]:
        return [a.to_json() for a in sorted(self._active.values(), key=_order)]

    def cleared(self) -> list[dict[str, Any]]:
        return [a.to_json() for a in sorted(self._cleared, key=_order)]

    def to_json(self, now: float, updating: bool) -> dict[str, Any]:
        return {
            "checked_at": _iso(now),
            "updating": bool(updating),
            "active": self.active(),
            "cleared": self.cleared(),
        }


def hours_to_floor(
    points: list[tuple[float, float]], floor: float, min_span_seconds: float
) -> float | None:
    """Hours until a falling series reaches ``floor``, from a least squares
    line through ``points`` (``(epoch seconds, value)``). ``None`` while the
    points span less than ``min_span_seconds``; :data:`NEVER_HOURS` when the
    value is not falling; 0 when it is already at or under the floor."""
    if len(points) < 3 or points[-1][0] - points[0][0] < min_span_seconds:
        return None
    n = len(points)
    mean_t = sum(t for t, _ in points) / n
    mean_v = sum(v for _, v in points) / n
    var = sum((t - mean_t) ** 2 for t, _ in points)
    if var <= 0:
        return None
    slope = sum((t - mean_t) * (v - mean_v) for t, v in points) / var  # per second
    current = points[-1][1]
    if current <= floor:
        return 0.0
    if slope >= 0:
        return NEVER_HOURS
    return (current - floor) / -slope / 3600.0


def _order(alert: _Alert) -> tuple[int, float, str]:
    return (0 if alert.flag.level == "critical" else 1, alert.since, alert.flag.key)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).isoformat()
