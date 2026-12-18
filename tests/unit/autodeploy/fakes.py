"""Fakes for the deployer's seams: the clock, the shell, the machine, HTTP,
the app, the launcher and the runner. No test calls git, GitHub, the real
app or the Task Scheduler."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.autodeploy.app_client import AppRefused, AppUnavailable, BackupFailed
from stonks.autodeploy.contract import (
    CURRENT_POINTER,
    HOLD_FILE,
    LAUNCHER_FILE,
    STOP_FILE,
    Blocker,
    DeployAuditRecord,
    DeployNotice,
    DrainRequest,
    DrainStatus,
    LauncherStatus,
    Migrations,
    Readiness,
    ReleasePointer,
    ResumeItem,
    ResumeReport,
    Roster,
)
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.http import HttpResponse, HttpUnavailable
from stonks.autodeploy.runner import AppRunner
from stonks.autodeploy.system import RunResult

T0 = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


class FakeClock:
    """Time moves only when someone sleeps; hooks run on every sleep."""

    def __init__(self, start: datetime = T0) -> None:
        self.t = start
        self.hooks: list[Callable[[], None]] = []
        self.slept = 0.0

    def now(self) -> datetime:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)
        self.slept += seconds
        for hook in list(self.hooks):
            hook()

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)


class FakeProc:
    def __init__(self, exit_code: int | None = None) -> None:
        self.code = exit_code
        self.terminated = False

    def poll(self) -> int | None:
        return self.code

    def terminate(self) -> None:
        self.terminated = True
        if self.code is None:
            self.code = 1

    def wait(self, timeout: float) -> int | None:
        return self.code


@dataclass
class FakeShell:
    """Answers by the first matching rule (a predicate over the args)."""

    rules: list[tuple[Callable[[list[str]], bool], Callable[..., RunResult]]] = field(
        default_factory=list
    )
    calls: list[dict[str, Any]] = field(default_factory=list)
    spawned: list[dict[str, Any]] = field(default_factory=list)
    proc_factory: Callable[[], FakeProc] = FakeProc

    def on(
        self, predicate: Callable[[list[str]], bool], result: RunResult | Callable[..., RunResult]
    ) -> None:
        handler = result if callable(result) else (lambda *a, **k: result)
        self.rules.append((predicate, handler))

    def run(self, args, *, cwd=None, env=None, timeout=None, low_priority=False) -> RunResult:
        self.calls.append(
            {"args": list(args), "cwd": cwd, "env": env, "low_priority": low_priority}
        )
        for predicate, handler in self.rules:
            if predicate(list(args)):
                return handler(list(args), cwd=cwd, env=env)
        return RunResult(0, "", "")

    def spawn(self, args, *, cwd=None, env=None, log=None) -> FakeProc:
        self.spawned.append({"args": list(args), "cwd": cwd, "env": env})
        return self.proc_factory()

    def commands(self) -> list[list[str]]:
        return [c["args"] for c in self.calls]


@dataclass
class FakeProbe:
    memory_gb: float = 32.0
    disk_gb: float = 500.0
    ports: set[int] = field(default_factory=set)
    alive: set[int] = field(default_factory=set)
    port_hook: Callable[[int], bool] | None = None
    #: pid -> start time; a pid missing here has an unknown start.
    started: dict[int, float] = field(default_factory=dict)
    #: The working set of the process serving the app port (0: none).
    app_gb: float = 0.0
    app_ports: list[int] = field(default_factory=list)

    def free_memory_bytes(self) -> int:
        return int(self.memory_gb * 1024**3)

    def app_memory_bytes(self, host: str, port: int) -> int:
        self.app_ports.append(port)
        return int(self.app_gb * 1024**3)

    def free_disk_bytes(self, path: Path) -> int:
        return int(self.disk_gb * 1024**3)

    def port_in_use(self, host: str, port: int) -> bool:
        if self.port_hook is not None:
            return self.port_hook(port)
        return port in self.ports

    def pid_alive(self, pid: int) -> bool:
        return pid in self.alive

    def process_started(self, pid: int) -> float | None:
        return self.started.get(pid)


@dataclass
class FakeHttp:
    """Routes ``(method, url prefix)`` to a response or a callable."""

    routes: list[tuple[str, str, Any]] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)

    def on(self, method: str, prefix: str, answer: Any) -> None:
        self.routes.insert(0, (method, prefix, answer))

    def request(self, method, url, *, headers=None, body=None, timeout=10.0) -> HttpResponse:
        self.requests.append({"method": method, "url": url, "headers": headers or {}, "body": body})
        for m, prefix, answer in self.routes:
            if m == method and url.startswith(prefix):
                if isinstance(answer, Exception):
                    raise answer
                if callable(answer):
                    return answer(method, url, headers or {}, body)
                return answer
        raise HttpUnavailable(f"no route for {method} {url}")


def json_response(status: int, data: Any, headers: dict[str, str] | None = None) -> HttpResponse:
    return HttpResponse(status, json.dumps(data, default=str).encode(), headers or {})


class FakeRunner(AppRunner):
    def __init__(self) -> None:
        self.is_running = True
        self.starts = 0
        self.force_stops: list[str] = []
        #: The dev checkout's own task, saved before the cutover.
        self.original: Callable[[], None] | None = None
        self.restored = 0

    def start(self) -> None:
        self.starts += 1
        self.is_running = True
        if self.restored and self.original is not None:
            self.original()

    def has_original(self) -> bool:
        return self.original is not None

    def restore_original(self) -> None:
        self.restored += 1
        self.is_running = False

    def running(self) -> bool:
        return self.is_running

    def force_stop(self, reason: str) -> None:
        self.force_stops.append(reason)


# ---- a fake app with a fake launcher -----------------------------------------------


@dataclass
class ReleaseBehaviour:
    """How a release behaves when the fake launcher starts it."""

    #: ``ok`` serves; ``crash`` exits with code 1 at once; ``unhealthy``
    #: serves once then stops answering.
    mode: str = "ok"
    #: Migrations it reports applied; ``None`` = what its pointer lists.
    migrations: Migrations | None = None
    sha_override: str | None = None


class FakeApp:
    """The app as the deployer sees it, plus a launcher that follows the
    ``hold``, ``stop`` and ``current.json`` files like ``run-app.ps1``."""

    def __init__(
        self, home: Path, clock: FakeClock, probe: FakeProbe, sha: str = "old" * 13 + "o"
    ) -> None:
        self.home = home
        self.clock = clock
        self.probe = probe
        self.up = True
        self.sha = sha
        self.migrations = Migrations(state=["001_init"], lake=["001_init"])
        self.blockers: list[Blocker] = []
        #: drain modes: drained, busy (stays draining, expires at deadline), refuse
        self.drain_mode = "drained"
        self.exits_on_request = True
        #: Seconds the process lives on after its port is free (it closes
        #: its stores, its workers end); the launcher still says ``serving``.
        self.exit_lag = 0.0
        self._gone_at: datetime | None = None
        self.backup_fails = False
        #: The app confirms its backup job's own check at once (a release
        #: from 2026-12-14 on). An older one leaves the check to the deployer.
        self.verified_in_job = True
        self.prepare_fails = False
        #: What happens while the backup is prepared (it takes a while).
        self.while_preparing: Callable[[], None] | None = None
        self.has_token = True
        self.readiness_fails = False
        self.current_drain: DrainStatus | None = None
        self.events: list[str] = []
        self.notices: list[DeployNotice] = []
        self.audits: list[DeployAuditRecord] = []
        self.released: list[str] = []
        self.starts = 0
        self.behaviours: dict[str, ReleaseBehaviour] = {}
        self.resume = ResumeReport(
            drain_id="d1",
            complete=True,
            items=[
                ResumeItem(
                    kind="backfill",
                    label="backfill (unit DU:2026-11-30)",
                    paused_as="parked",
                    outcome="resumed",
                )
            ],
        )
        self.roster_value = Roster()
        self._unhealthy_after: datetime | None = None
        #: The launcher is busy starting a release (``db init``, then ``serve``
        #: before it binds its port) until this time. Like ``run-app.ps1`` it
        #: reads ``current.json`` again only after that app exits.
        self.starting_until: datetime | None = None
        probe.port_hook = lambda port: self.up
        clock.hooks.append(self.launcher_step)

    # -- the launcher (run-app.ps1) --------------------------------------------------

    def launcher_status(self) -> LauncherStatus | None:
        return read_model(self.home / LAUNCHER_FILE, LauncherStatus)

    def begin_start(self, sha: str, seconds: float, phase: str = "db_init") -> None:
        """The launcher just started ``sha`` (a reboot): the app does not
        answer and its port is free for ``seconds``, then it serves."""
        previous = self.launcher_status()
        self.up = False
        self.starting_until = self.clock.now() + timedelta(seconds=seconds)
        write_json(
            self.home / LAUNCHER_FILE,
            LauncherStatus(
                phase=phase,  # type: ignore[arg-type]
                sha=sha,
                start_count=(previous.start_count if previous else 0) + 1,
                at=self.clock.now(),
            ),
        )
        self.events.append(f"boot {sha[:7]}")

    def launcher_step(self) -> None:
        if self._gone_at is not None:
            if self.clock.now() < self._gone_at:
                return
            self._gone_at = None
            self._write_exited()
        if self.starting_until is not None:
            if self.clock.now() < self.starting_until:
                return
            status = self.launcher_status()
            assert status is not None
            write_json(
                self.home / LAUNCHER_FILE,
                status.model_copy(update={"phase": "serving", "at": self.clock.now()}),
            )
            self.starting_until = None
            self.up = True
            self.sha = status.sha or self.sha
            return
        if self._unhealthy_after is not None and self.clock.now() >= self._unhealthy_after:
            self.up = False
        if self.up:
            return
        if (self.home / STOP_FILE).exists() or (self.home / HOLD_FILE).exists():
            return
        pointer = read_model(self.home / CURRENT_POINTER, ReleasePointer)
        if pointer is None:
            return
        previous = self.launcher_status()
        count = (previous.start_count if previous else 0) + 1
        behaviour = self.behaviours.get(pointer.sha, ReleaseBehaviour())
        crash_looping = (
            previous is not None and previous.sha == pointer.sha and previous.phase == "backoff"
        )
        if crash_looping and behaviour.mode == "crash":
            return  # in crash backoff: the release keeps failing
        self.starts += 1
        self.events.append(f"start {pointer.sha[:7]}")
        if behaviour.mode == "crash":
            write_json(
                self.home / LAUNCHER_FILE,
                LauncherStatus(
                    phase="backoff",
                    sha=pointer.sha,
                    start_count=count,
                    last_exit_code=1,
                    at=self.clock.now(),
                ),
            )
            return
        write_json(
            self.home / LAUNCHER_FILE,
            LauncherStatus(
                phase="serving", sha=pointer.sha, start_count=count, at=self.clock.now()
            ),
        )
        self.up = True
        self.current_drain = None
        self.sha = behaviour.sha_override or pointer.sha
        self.migrations = behaviour.migrations or pointer.migrations
        self._unhealthy_after = None
        if behaviour.mode == "unhealthy":
            self._unhealthy_after = self.clock.now() + timedelta(seconds=30)

    # -- the AppClient surface ---------------------------------------------------------

    def _need_up(self, what: str) -> None:
        if not self.up:
            raise AppUnavailable(f"the app did not answer {what}")

    def health(self) -> bool:
        return self.up

    def readiness(self) -> Readiness:
        self._need_up("readiness")
        if self.readiness_fails:
            raise AppUnavailable("readiness timed out")
        return Readiness(
            sha=self.sha,
            blockers=self.blockers,
            migrations=self.migrations,
            drain=self.current_drain,
        )

    def drain(self, request: DrainRequest) -> DrainStatus:  # type: ignore[override]
        self._need_up("drain")
        self.events.append(f"drain {request.origin} long_jobs={request.long_jobs}")
        now = self.clock.now()
        if self.drain_mode == "refuse":
            raise AppRefused("a tick is due in 5 minutes")
        state = "drained" if self.drain_mode == "drained" else "draining"
        self.drain_status_value = DrainStatus(
            id="d1",
            state=state,
            origin=request.origin,
            reason=request.reason,
            deploy_id=request.deploy_id,
            started_at=now,
            deadline_at=now + timedelta(seconds=request.deadline_s),
            expires_at=now + timedelta(seconds=request.expiry_s),
        )
        self.drain_request = request
        return self.drain_status_value

    def drain_status(self) -> DrainStatus | None:
        self._need_up("drain status")
        status = self.drain_status_value
        if status.state == "draining" and self.clock.now() >= status.deadline_at:
            from stonks.autodeploy.contract import DrainItem

            status = status.model_copy(
                update={
                    "state": "expired",
                    "items": [
                        DrainItem(
                            participant="jobs",
                            kind="lab_run",
                            label="lab run 'Momentum'",
                            state="busy",
                        )
                    ],
                }
            )
            self.drain_status_value = status
            self.events.append("drain expired")
        return status

    def drain_cancel(self, reason: str) -> None:
        self._need_up("drain cancel")
        self.events.append("drain cancel")

    def drain_exit(self) -> None:
        self._need_up("exit")
        self.events.append("exit requested")
        self.exit_asked_at = self.clock.now()
        if self.exits_on_request:
            self.up = False
            if self.exit_lag:
                self._gone_at = self.clock.now() + timedelta(seconds=self.exit_lag)
            else:
                self._write_exited()

    def _write_exited(self) -> None:
        status = self.launcher_status()
        write_json(
            self.home / LAUNCHER_FILE,
            LauncherStatus(
                phase="exited",
                sha=status.sha if status else self.sha,
                start_count=status.start_count if status else 0,
                last_exit_code=75,
                at=self.clock.now(),
            ),
        )

    def drain_release(self, deploy_id: str) -> None:
        self._need_up("release")
        self.released.append(deploy_id)
        self.events.append("release")

    def resume_report(self) -> ResumeReport | None:
        self._need_up("resume report")
        return self.resume

    def notice(self, notice: DeployNotice) -> None:
        self._need_up("notice")
        self.notices.append(notice)

    def audit(self, record: DeployAuditRecord) -> None:
        self._need_up("audit")
        self.audits.append(record)

    def banner(self, eta_seconds: int, text: str | None = None) -> None:
        self._need_up("banner")
        self.events.append(f"banner {eta_seconds}")
        self.banner_at = self.clock.now()

    def roster(self) -> Roster:
        self._need_up("roster")
        return self.roster_value

    def prepare_backup(self, clock, *, timeout_s: float, stall_s: float, on_wait=None) -> bool:
        self._need_up("prepare")
        self.events.append("prepare backup")
        if self.while_preparing is not None:
            self.while_preparing()
        if self.prepare_fails:
            raise BackupFailed("preparing the backup failed: the disk is full")
        return True

    def backup(
        self,
        clock,
        *,
        drain_id: str | None,
        timeout_s: float,
        stall_s=None,
        on_wait=None,
        verify=None,
    ) -> str:
        self._need_up("backup")
        self.events.append(f"backup drain={drain_id}")
        if self.backup_fails:
            raise BackupFailed("the backup job ended failed")
        if not self.verified_in_job and verify is not None:
            verify("b-20261206-1200", lambda: self.events.append("backup status"))
        return "b-20261206-1200"


def make_zip(path: Path, files: dict[str, str]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
