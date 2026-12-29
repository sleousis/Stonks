"""The coarse board: the platform parts in the shape of the app's
``GET /api/status/components``, for the public status page
(``deploy/status``, docs/status-page.md, docs/monitoring.md).

Parts: ``containers``, ``resources``, ``model_server``, ``updates`` and the
monitor's own ``monitoring``. A top-level ``updating`` flag is true while the
auto deployer drains, backs up, swaps, gates or rolls back, so the page can
say "updating", not "down".

Public-safe by construction: a state, a fixed sentence per state and
timestamps. Never a figure, a service name, a host, a path or log text (a
test bans them). The detail stays on the token-protected detail routes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from stonks.platform_monitor.alerts import Flag
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.rules import PartState, RuleState, worst
from stonks.platform_monitor.settings import MetricRule, MonitorSettings

__all__ = [
    "MESSAGES",
    "PART_NAMES",
    "Assessor",
    "PartView",
    "board_json",
    "is_updating",
    "monitoring_part",
    "overall",
]

PART_NAMES: dict[str, str] = {
    "containers": "Containers",
    "resources": "Server resources",
    "model_server": "AI model server",
    "updates": "Updates",
    "monitoring": "Monitoring",
}

_NO_READING = "No reading yet."

MESSAGES: dict[str, dict[str, str]] = {
    "containers": {
        "up": "Every service is running and healthy.",
        "degraded": "A service is starting, busy or being updated.",
        "down": "A service is down or keeps restarting.",
        "off": "No containers run on this server yet.",
        "unknown": _NO_READING,
    },
    "resources": {
        "up": "Processor, memory, disks and clock are fine.",
        "degraded": "The server is under pressure or a disk is missing.",
        "down": "The server is out of room or its clock is wrong.",
        "off": "Not watched here.",
        "unknown": _NO_READING,
    },
    "model_server": {
        "up": "The model server and the graphics card are working.",
        "degraded": "The graphics card is nearly full or running hot.",
        "down": "The model server or the graphics card is not working.",
        "off": "No model server is set up here.",
        "unknown": _NO_READING,
    },
    "updates": {
        "up": "Updates go in as planned.",
        "degraded": "Updates are paused, waiting, stopped or were rolled back.",
        "down": "An update failed and the app stayed stopped.",
        "off": "Updates are not automatic here.",
        "unknown": _NO_READING,
    },
    "monitoring": {
        "up": "Every part is being read.",
        "degraded": "Some readings are missing.",
        "down": "The monitor stopped reading.",
        "off": "Not watched here.",
        "unknown": _NO_READING,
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
    """Turns readings into part states and alert flags. Stateful: rules hold
    and clear over successive readings, so feed it every reading in time
    order.

    After :meth:`assess`, :attr:`flags` holds the alerts of that pass
    (``alerts.py``): a critical flag for every condition that makes a part
    ``down``, a warning flag for every degraded level worth telling an
    admin about."""

    def __init__(self, settings: MonitorSettings) -> None:
        self.settings = settings
        self._rules: dict[str, RuleState] = {}
        self._holds = _Holds()
        self.flags: list[Flag] = []

    def _flag(self, kind: str, subject: str | None = None) -> None:
        self.flags.append(Flag(kind, subject))

    def _rule(self, series: str, rule: MetricRule, value: float | None, now: float) -> PartState:
        state = self._rules.get(series)
        if state is None:
            state = self._rules[series] = RuleState(rule)
        return state.update(value, now)

    def assess(
        self,
        readings: dict[str, SourceReading],
        now: float,
        disk_hours_left: dict[str, float] | None = None,
    ) -> dict[str, PartView]:
        """Part states for ``readings``. ``disk_hours_left`` (per disk
        label, from the history) feeds the disk trend warning only."""
        self.flags = []
        parts = {
            "containers": self._containers(readings, now),
            "resources": self._resources(readings, now),
            "model_server": self._model_server(readings, now),
            "updates": self._updates(readings),
        }
        self._log_errors(readings)
        self._disk_trend(disk_hours_left or {}, now)
        return parts

    # ---- warnings that never change a part ------------------------------------------
    def _log_errors(self, readings: dict[str, SourceReading]) -> None:
        logs = readings.get("logs")
        if logs is None or not logs.ok:
            return
        rule = self.settings.thresholds.log_errors
        for name, value in logs.metrics.items():
            if not (name.startswith("logs.") and name.endswith(".errors")):
                continue
            if self._rule(name, rule, value, logs.measured_at) != "up":
                self._flag("error_spike", name.split(".")[1])

    def _disk_trend(self, hours_left: dict[str, float], now: float) -> None:
        rule = self.settings.thresholds.disk_hours_to_floor
        for label, hours in hours_left.items():
            if self._rule(f"trend.disk.{label}", rule, hours, now) != "up":
                self._flag("disk_trend", label)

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

        def judge(series: str, rule: MetricRule, value: float | None, why: str) -> PartState:
            state = self._rule(series, rule, value, at)
            states.append(state)
            if state != "up":
                reasons.append(f"{why}: {state}")
            return state

        ram = m.get("host.ram_available_gb")
        if judge("host.ram_available_gb", t.ram_available_gb, ram, "RAM") != "up":
            # a warning: the owner PC often runs near its RAM floor (plan 5)
            self._flag("host_ram_low")
        judge("host.cpu_pct", t.cpu_pct, m.get("host.cpu_pct"), "CPU")
        for name, value in m.items():
            if name.startswith("host.disk.") and name.endswith(".free_pct"):
                label = name.split(".")[2]
                disk = judge(name, t.disk_free_pct, value, f"disk {label}")
                if disk == "down":
                    self._flag("disk_full", label)
                elif disk == "degraded":
                    self._flag("disk_low", label)
        for row in host.detail.get("disks", []):
            # Gone, so no figure above judged it. Never down: a missing disk
            # goes to the admins as a warning, it does not page.
            label = str(row.get("key"))
            gone = row.get("readable") is False
            if gone:
                states.append("degraded")
                reasons.append(f"disk {label} cannot be read")
            hold = self.settings.disk_missing_hold_seconds
            if self._holds.held(f"disk.{label}.missing", gone, at, hold):
                self._flag("disk_missing", label)
        clock = readings.get("clock")
        if clock is not None and clock.ok and "clock.skew_seconds" in clock.metrics:
            skew = abs(clock.metrics["clock.skew_seconds"])
            skewed = judge("clock.skew_seconds", t.clock_skew_seconds, skew, "clock skew")
            if skewed == "down":
                self._flag("clock_wrong")
            elif skewed == "degraded":
                self._flag("clock_skew")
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
            self._flag("vram_high")
        if temp != "up":
            reasons.append(f"temperature: {temp}")
            self._flag("gpu_hot")
        return PartView(worst("up", vram, temp), at, tuple(reasons))

    # ---- AI model server --------------------------------------------------------------
    def _model_server(self, readings: dict[str, SourceReading], now: float) -> PartView:
        s = self.settings
        gpu = self._gpu(readings, now)
        states: list[PartState] = [gpu.state]
        reasons = list(gpu.reasons)
        at = gpu.measured_at
        if s.model_server_process or s.model_server_service:
            seen = False
            known = False
            host = readings.get("host")
            if s.model_server_process and host is not None:
                known = True
                at = host.measured_at
                seen |= any(
                    p.get("name") == s.model_server_process and p.get("count", 0) > 0
                    for p in host.detail.get("processes", [])
                )
            box = readings.get("containers")
            if s.model_server_service and box is not None and box.ok:
                known = True
                at = box.measured_at
                seen |= any(
                    r.get("service") == s.model_server_service and r.get("state") == "running"
                    for r in box.detail.get("services", [])
                )
            if not known:
                states.append("unknown")
            elif self._holds.held(
                "model.gone", not seen, at if at is not None else now, s.container_down_hold_seconds
            ):
                states.append("degraded" if is_updating(readings) else "down")
                reasons.append("the model server is not running")
            elif not seen:
                states.append("degraded")
                reasons.append("the model server is not running (waiting)")
            else:
                states.append("up")
        return PartView(worst(*states), at, tuple(reasons))

    # ---- updates -----------------------------------------------------------------------
    def _updates(self, readings: dict[str, SourceReading]) -> PartView:
        if self.settings.deploy_state_path is None:
            return PartView("off", None)
        deploy = readings.get("deploy")
        if deploy is None:
            return PartView("unknown", None)
        at = deploy.measured_at
        if not deploy.available:
            return PartView("off", at)
        if not deploy.ok:
            return PartView("unknown", at, ("state file unreadable",))
        phase = str(deploy.detail.get("phase") or "idle")
        silent = bool(deploy.detail.get("silent"))
        hold = self.settings.deploy_silent_hold_seconds
        if self._holds.held("deployer.silent", silent, at, hold):
            self._flag("deployer_silent")
        if phase == "failed_down":
            return PartView("down", at, ("an update failed and the app stayed stopped",))
        if silent:
            # What it last wrote says nothing about now.
            return PartView("degraded", at, (f"the deployer stopped reporting in {phase}",))
        if deploy.detail.get("paused") or phase in ("deferred", "rolling_back"):
            return PartView("degraded", at, (f"deployer {phase}",))
        return PartView("up", at, (f"deployer {phase}",) if phase != "idle" else ())

    # ---- containers ----------------------------------------------------------------
    def _containers(self, readings: dict[str, SourceReading], now: float) -> PartView:
        s = self.settings
        if s.bridge_url is None:
            return PartView("off", None)
        reading = readings.get("containers")
        updating = is_updating(readings)
        host = readings.get("host")
        hold = s.container_down_hold_seconds
        reasons: list[str] = []
        states: list[PartState] = []

        def bad(
            key: str, condition: bool, at: float, why: str, flag: Flag, held: float = hold
        ) -> None:
            if self._holds.held(key, condition, at, held):
                states.append("degraded" if updating else "down")
                reasons.append(why + (" (updating)" if updating else ""))
                if not updating:
                    self.flags.append(flag)
            elif condition:
                states.append("degraded")
                reasons.append(why + " (waiting)")

        if s.vm_expected and host is not None:
            vm_gone = host.metrics.get("host.vm_running") == 0.0
            bad("vm.gone", vm_gone, host.measured_at, "the WSL VM is not running", Flag("vm_gone"))
        if reading is None:
            return PartView(worst("unknown", *states), None, tuple(reasons))
        at = reading.measured_at
        bad(
            "bridge.unreachable",
            not reading.ok,
            at,
            "the bridge does not answer",
            Flag("bridge_silent"),
        )
        if not reading.ok:
            return PartView(worst("unknown", *states), at, tuple(reasons))

        rows = [r for r in reading.detail.get("services", []) if isinstance(r, dict)]
        for service in s.expected_services:
            mine = [r for r in rows if r.get("service") == service]
            healthy = [
                r for r in mine if r.get("state") == "running" and r.get("health") != "unhealthy"
            ]
            bad(
                f"svc.{service}.down",
                not healthy,
                at,
                f"{service} not running or unhealthy",
                Flag("container_down", service),
            )
            if any(r.get("health") == "starting" for r in healthy):
                states.append("degraded")
                reasons.append(f"{service} starting")
        for row in rows:
            name = str(row.get("name") or row.get("service"))
            subject = str(row.get("service") or name)
            if int(row.get("crashes_recent") or 0) >= s.restart_loop_count:
                states.append("degraded" if updating else "down")
                reasons.append(f"{name} crash loop")
                if not updating:
                    self._flag("crash_loop", subject)
            if int(row.get("ooms_recent") or 0) > 0:
                states.append("down")
                reasons.append(f"{name} out of memory")
                self._flag("oom_kill", subject)
            mem_state = self._rule(
                f"containers.{name}.mem_pct", s.thresholds.container_mem_pct, row.get("mem_pct"), at
            )
            if mem_state != "up":
                states.append(mem_state)
                reasons.append(f"{name} memory near its limit")
                self._flag("container_memory", subject)
        if updating and not states:
            states.append("degraded")
            reasons.append("update in progress")
        return PartView(worst("up", *states), at, tuple(reasons))


def is_updating(readings: dict[str, SourceReading]) -> bool:
    """True while the deployer is in an updating phase (fresh state only)."""
    deploy = readings.get("deploy")
    return bool(deploy is not None and deploy.ok and deploy.detail.get("updating"))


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


def board_json(parts: dict[str, PartView], now: float, updating: bool = False) -> dict[str, Any]:
    """The public-safe board. Only states, fixed sentences, times and the
    ``updating`` flag."""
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
        "updating": bool(updating),
        "components": components,
    }
