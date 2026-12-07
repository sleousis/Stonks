"""The coarse board: four platform parts in the shape of the app's
``GET /api/status/components``, for the public status page.

Public-safe by construction: a state, a fixed sentence per state and
timestamps. Never a figure, a service name, a host, a path or log text (a
test bans them). The detail stays on the token-protected detail routes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.rules import PartState, RuleState, worst
from stonks.platform_monitor.settings import MetricRule, MonitorSettings

__all__ = [
    "MESSAGES",
    "PART_NAMES",
    "Assessor",
    "PartView",
    "board_json",
    "monitoring_part",
    "overall",
]

PART_NAMES: dict[str, str] = {
    "containers": "Containers",
    "resources": "Server resources",
    "gpu": "AI model server GPU",
    "monitoring": "Monitoring",
}

MESSAGES: dict[str, dict[str, str]] = {
    "containers": {
        "up": "Every service is running and healthy.",
        "degraded": "A service is starting, busy or being updated.",
        "down": "A service is down or keeps restarting.",
        "off": "No containers run here yet.",
        "unknown": "No reading yet.",
    },
    "resources": {
        "up": "Memory, disk, processor and clock are fine.",
        "degraded": "The server is under pressure.",
        "down": "The server is out of room or its clock is wrong.",
        "off": "Not watched here.",
        "unknown": "No reading yet.",
    },
    "gpu": {
        "up": "The GPU answers and has room.",
        "degraded": "The GPU is nearly full or running hot.",
        "down": "The GPU does not answer or is too hot.",
        "off": "No GPU is set up here.",
        "unknown": "No reading yet.",
    },
    "monitoring": {
        "up": "Every part is being read.",
        "degraded": "Some readings are missing.",
        "down": "The monitor stopped reading.",
        "off": "Not watched here.",
        "unknown": "No reading yet.",
    },
}


@dataclass(frozen=True)
class PartView:
    state: PartState
    measured_at: float | None
    #: Why, for the admin detail view only (never on the board).
    reasons: tuple[str, ...] = ()


class _Holds:
    """How long a condition has held, per key."""

    def __init__(self) -> None:
        self._since: dict[str, float] = {}

    def held(self, key: str, condition: bool, now: float, hold: float) -> bool:
        if not condition:
            self._since.pop(key, None)
            return False
        since = self._since.setdefault(key, now)
        return now - since >= hold


class Assessor:
    """Turns readings into part states. Stateful: rules hold and clear over
    successive readings, so feed it every reading in time order."""

    def __init__(self, settings: MonitorSettings) -> None:
        self.settings = settings
        self._rules: dict[str, RuleState] = {}
        self._holds = _Holds()

    def _rule(self, series: str, rule: MetricRule, value: float | None, now: float) -> PartState:
        state = self._rules.get(series)
        if state is None:
            state = self._rules[series] = RuleState(rule)
        return state.update(value, now)

    def assess(self, readings: dict[str, SourceReading], now: float) -> dict[str, PartView]:
        return {
            "containers": self._containers(readings, now),
            "resources": self._resources(readings, now),
            "gpu": self._gpu(readings, now),
        }

    # ---- resources ---------------------------------------------------------------
    def _resources(self, readings: dict[str, SourceReading], now: float) -> PartView:
        host = readings.get("host")
        if host is None:
            return PartView("unknown", None)
        t = self.settings.thresholds
        m = host.metrics
        at = host.measured_at
        states: list[PartState] = []
        reasons: list[str] = []

        def judge(series: str, rule: MetricRule, value: float | None, why: str) -> None:
            state = self._rule(series, rule, value, at)
            states.append(state)
            if state != "up":
                reasons.append(f"{why}: {state}")

        judge("host.ram_available_gb", t.ram_available_gb, m.get("host.ram_available_gb"), "RAM")
        judge("host.cpu_pct", t.cpu_pct, m.get("host.cpu_pct"), "CPU")
        for name, value in m.items():
            if name.startswith("host.disk.") and name.endswith(".free_pct"):
                judge(name, t.disk_free_pct, value, f"disk {name.split('.')[2]}")
        clock = readings.get("clock")
        if clock is not None and clock.ok and "clock.skew_seconds" in clock.metrics:
            skew = abs(clock.metrics["clock.skew_seconds"])
            judge("clock.skew_seconds", t.clock_skew_seconds, skew, "clock skew")
        return PartView(worst("up", *states), at, tuple(reasons))

    # ---- GPU -----------------------------------------------------------------------
    def _gpu(self, readings: dict[str, SourceReading], now: float) -> PartView:
        if self.settings.gpu == "off":
            return PartView("off", None)
        gpu = readings.get("gpu")
        if gpu is None:
            return PartView("unknown", None)
        at = gpu.measured_at
        failing = self._holds.held(
            "gpu.failing", not gpu.ok, at, 3 * self.settings.gpu_every_seconds
        )
        if not gpu.available:
            return PartView("down" if self.settings.gpu == "on" else "off", at)
        if not gpu.ok:
            return PartView("down" if failing else "unknown", at, ("GPU read failed",))
        t = self.settings.thresholds
        reasons: list[str] = []
        vram = self._rule(
            "gpu.vram_used_pct", t.vram_used_pct, gpu.metrics.get("gpu.vram_used_pct"), at
        )
        temp = self._rule("gpu.temp_c", t.gpu_temp_c, gpu.metrics.get("gpu.temp_c"), at)
        if vram != "up":
            reasons.append(f"VRAM: {vram}")
        if temp != "up":
            reasons.append(f"temperature: {temp}")
        return PartView(worst("up", vram, temp), at, tuple(reasons))

    # ---- containers ----------------------------------------------------------------
    def _containers(self, readings: dict[str, SourceReading], now: float) -> PartView:
        s = self.settings
        if s.bridge_url is None:
            return PartView("off", None)
        reading = readings.get("containers")
        deploy = readings.get("deploy")
        updating = bool(deploy and deploy.detail.get("updating"))
        host = readings.get("host")
        hold = s.container_down_hold_seconds
        reasons: list[str] = []
        states: list[PartState] = []

        def bad(key: str, condition: bool, at: float, why: str, held: float = hold) -> None:
            if self._holds.held(key, condition, at, held):
                states.append("degraded" if updating else "down")
                reasons.append(why + (" (updating)" if updating else ""))
            elif condition:
                states.append("degraded")
                reasons.append(why + " (waiting)")

        if s.vm_expected and host is not None:
            vm_gone = host.metrics.get("host.vm_running") == 0.0
            bad("vm.gone", vm_gone, host.measured_at, "the WSL VM is not running")
        if reading is None:
            return PartView(worst("unknown", *states), None, tuple(reasons))
        at = reading.measured_at
        bad("bridge.unreachable", not reading.ok, at, "the bridge does not answer")
        if not reading.ok:
            return PartView(worst("unknown", *states), at, tuple(reasons))

        rows: dict[str, dict[str, Any]] = {
            str(r["service"]): r for r in reading.detail.get("services", []) if isinstance(r, dict)
        }
        for service in s.expected_services:
            row = rows.get(service)
            running = row is not None and row.get("state") == "running"
            unhealthy = row is not None and row.get("health") == "unhealthy"
            bad(
                f"svc.{service}.down",
                not running or unhealthy,
                at,
                f"{service} not running or unhealthy",
            )
            if row is not None and row.get("health") == "starting":
                states.append("degraded")
                reasons.append(f"{service} starting")
        for service, row in rows.items():
            if int(row.get("crashes_recent") or 0) >= s.restart_loop_count:
                states.append("degraded" if updating else "down")
                reasons.append(f"{service} crash loop")
            if int(row.get("ooms_recent") or 0) > 0:
                states.append("down")
                reasons.append(f"{service} out of memory")
            mem_state = self._rule(
                f"containers.{service}.mem_pct",
                s.thresholds.container_mem_pct,
                row.get("mem_pct"),
                at,
            )
            if mem_state != "up":
                states.append(mem_state)
                reasons.append(f"{service} memory near its limit")
        if updating and not states:
            states.append("degraded")
            reasons.append("update in progress")
        return PartView(worst("up", *states), at, tuple(reasons))


def monitoring_part(
    settings: MonitorSettings,
    readings: dict[str, SourceReading],
    enabled: list[str],
    heartbeat: float | None,
    now: float,
) -> PartView:
    """The monitor's own part, judged at answer time."""
    if heartbeat is None:
        return PartView("unknown", None)
    if now - heartbeat > settings.stale_after_seconds:
        return PartView("down", heartbeat, ("no pass finished recently",))
    reasons: list[str] = []
    for key in enabled:
        reading = readings.get(key)
        if reading is None:
            reasons.append(f"{key}: no reading")
        elif not reading.ok:
            reasons.append(f"{key}: read failed")
    host = readings.get("host")
    rss = host.metrics.get("host.monitor_rss_mb") if host else None
    if rss is not None and rss > settings.self_rss_cap_mb:
        reasons.append("monitor over its memory budget")
    return PartView("degraded" if reasons else "up", heartbeat, tuple(reasons))


def overall(states: list[PartState]) -> str:
    if "down" in states:
        return "down"
    if any(s in ("degraded", "unknown") for s in states):
        return "degraded"
    return "up"


def _iso(ts: float | None) -> str | None:
    return None if ts is None else datetime.fromtimestamp(ts, tz=UTC).isoformat()


def board_json(parts: dict[str, PartView], now: float) -> dict[str, Any]:
    """The public-safe board. Only states, fixed sentences and times."""
    components: dict[str, Any] = {}
    for key, part in parts.items():
        components[key] = {
            "name": PART_NAMES[key],
            "group": "platform",
            "state": part.state,
            "message": MESSAGES[key][part.state],
            "measured_at": _iso(part.measured_at),
            "age_seconds": None
            if part.measured_at is None
            else round(max(now - part.measured_at, 0.0), 1),
            "refreshing": False,
        }
    return {
        "checked_at": _iso(now),
        "overall": overall([p.state for p in parts.values()]),
        "components": components,
    }
