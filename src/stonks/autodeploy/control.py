"""Commands from the console and the CLI (the inbox), the pause switch and
the two locks (REQ-OPS-CD-26, CD-31, CD-32)."""

from __future__ import annotations

import contextlib
import json
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.autodeploy.contract import (
    CLAIM_FILE,
    DEPLOY_LOCK,
    DONE_DIR,
    INBOX_DIR,
    INSTANCE_LOCK,
    PAUSE_FILE,
    ControlAction,
    ControlCommand,
    ControlDone,
    ControlOutcome,
    PauseInfo,
)
from stonks.autodeploy.files import append_line, read_json, read_model, write_json
from stonks.autodeploy.journal import Journal
from stonks.autodeploy.system import SystemProbe


class Inbox:
    """``control/inbox/*.json``: run in arrival order, each outcome kept in
    ``control/done``. A command that takes minutes is claimed before it
    starts, so one cut off by a crash is answered, never run again."""

    def __init__(self, home: Path) -> None:
        self.inbox = home / INBOX_DIR
        self.done = home / DONE_DIR
        self._claim = home / CLAIM_FILE

    def submit(self, command: ControlCommand) -> Path:
        path = self.inbox / f"{command.id}.json"
        write_json(path, command)
        return path

    def pending(self) -> list[ControlCommand]:
        if not self.inbox.is_dir():
            return []
        commands: list[tuple[datetime, str, ControlCommand]] = []
        for path in self.inbox.glob("*.json"):
            command = read_model(path, ControlCommand)
            if command is None:
                # Unreadable: keep it out of the way, with a note.
                self._bad(path)
                continue
            commands.append((command.at, path.name, command))
        return [c for _, _, c in sorted(commands, key=lambda t: (t[0], t[1]))]

    def complete(
        self, command: ControlCommand, outcome: ControlOutcome, detail: str, now: datetime
    ) -> ControlDone:
        done = ControlDone(**command.model_dump(), outcome=outcome, detail=detail, done_at=now)
        write_json(self.done / f"{command.id}.json", done)
        (self.inbox / f"{command.id}.json").unlink(missing_ok=True)
        if self.claimed() == command.id:
            self.unclaim()
        return done

    def claim(self, command: ControlCommand) -> None:
        """``command`` starts now (on the disk before this returns)."""
        self.unclaim()
        append_line(self._claim, {"id": command.id})

    def claimed(self) -> str | None:
        """The command that was started and has no answer yet."""
        data = read_json(self._claim)
        return str(data["id"]) if data and data.get("id") else None

    def unclaim(self) -> None:
        self._claim.unlink(missing_ok=True)

    def outcome(self, command_id: str) -> ControlDone | None:
        return read_model(self.done / f"{command_id}.json", ControlDone)

    def _bad(self, path: Path) -> None:
        self.done.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.replace(path, self.done / f"unreadable-{path.name}")


def new_command(
    action: ControlAction, actor: str, reason: str, now: datetime, **extra: Any
) -> ControlCommand:
    return ControlCommand.model_validate(
        {
            "id": uuid.uuid4().hex,
            "action": action,
            "actor": actor,
            "reason": reason,
            "at": now,
            **extra,
        }
    )


class PauseSwitch:
    """``paused.json`` in the deploy home: survives every restart (CD-31)."""

    def __init__(self, home: Path) -> None:
        self.path = home / PAUSE_FILE

    def get(self) -> PauseInfo | None:
        return read_model(self.path, PauseInfo) if self.path.exists() else None

    def pause(self, by: str, reason: str, at: datetime) -> None:
        write_json(self.path, PauseInfo(by=by, reason=reason, at=at))

    def resume(self) -> None:
        self.path.unlink(missing_ok=True)


@dataclass
class LockHolder:
    pid: int
    deploy_id: str
    started_at: datetime
    step: str = ""
    pid_started: float | None = None
    #: The work may go on, or be half done, without its deployer.
    keep_if_dead: bool = False


class LockBusy(RuntimeError):
    def __init__(self, holder: LockHolder) -> None:
        super().__init__(f"a deploy is running ({holder.deploy_id}, step {holder.step or 'start'})")
        self.holder = holder


def _started(probe: SystemProbe, pid: int) -> float | None:
    getter = getattr(probe, "process_started", None)
    try:
        return getter(pid) if getter is not None else None
    except Exception:
        return None


def _alive(probe: SystemProbe, pid: int, started: Any) -> bool:
    """``pid`` runs and is the same process that wrote the lock: a pid
    Windows gave to another process since is not (review finding 11)."""
    if not pid or not probe.pid_alive(pid):
        return False
    if started is None:
        return True
    now_started = _started(probe, pid)
    if now_started is None:
        return True
    try:
        return abs(float(started) - now_started) < 2.0
    except (TypeError, ValueError):
        return True


def _create_exclusive(path: Path, data: dict) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, default=str)
    return True


class DeployLock:
    """``deploy.lock``: one deploy, restart or rollback at a time. A lock
    whose pid is dead is taken over at once, except while the journal shows
    a deploy to resume or the holder asked to be left alone (a restore).
    Then only the deployer that resumes that very deploy gets it at once,
    and anybody else after ``stale``."""

    def __init__(
        self, home: Path, probe: SystemProbe, stale: timedelta = timedelta(hours=2)
    ) -> None:
        self.path = home / DEPLOY_LOCK
        self.journal = Journal(home)
        self.probe = probe
        self.stale = stale

    def holder(self) -> LockHolder | None:
        data = read_json(self.path)
        if data is None:
            return None
        try:
            return LockHolder(
                pid=int(data["pid"]),
                deploy_id=str(data["deploy_id"]),
                started_at=datetime.fromisoformat(str(data["started_at"])),
                step=str(data.get("step", "")),
                pid_started=data.get("pid_started"),
                keep_if_dead=bool(data.get("keep_if_dead")),
            )
        except (KeyError, ValueError, TypeError):
            return None

    def blocking(self, now: datetime, *, resume_id: str | None = None) -> LockHolder | None:
        """The holder that keeps others out now, if any."""
        holder = self.holder()
        if holder is None or holder.pid == os.getpid():
            return None
        if _alive(self.probe, holder.pid, holder.pid_started):
            return holder
        if resume_id is not None and holder.deploy_id == resume_id:
            return None
        if now - holder.started_at >= self.stale:
            return None
        if holder.keep_if_dead or self.journal.open_deploy() is not None:
            return holder
        return None

    def acquire(
        self,
        deploy_id: str,
        now: datetime,
        *,
        resume_id: str | None = None,
        keep_if_dead: bool = False,
    ) -> str | None:
        """Take the lock. Returns a takeover note when an old lock was taken
        over. Raises :class:`LockBusy` while another deploy holds it.
        ``keep_if_dead``: nobody takes it over at once when this process dies."""
        data = {
            "pid": os.getpid(),
            "pid_started": _started(self.probe, os.getpid()),
            "deploy_id": deploy_id,
            "started_at": now.isoformat(),
            "step": "",
            "keep_if_dead": keep_if_dead,
        }
        if _create_exclusive(self.path, data):
            return None
        holder = self.holder()
        if holder is not None and holder.pid == os.getpid() and holder.deploy_id == deploy_id:
            return None
        blocking = self.blocking(now, resume_id=resume_id)
        if blocking is not None:
            raise LockBusy(blocking)
        write_json(self.path, data)
        if holder is None:
            return "took over an unreadable deploy lock"
        return f"took over the deploy lock of {holder.deploy_id} (pid {holder.pid} is gone)"

    def step(self, step: str) -> None:
        data = read_json(self.path)
        if data is not None and int(data.get("pid", -1)) == os.getpid():
            data["step"] = step
            write_json(self.path, data)

    def release(self) -> None:
        holder = self.holder()
        if holder is None or holder.pid == os.getpid():
            self.path.unlink(missing_ok=True)


class InstanceBusy(RuntimeError):
    pass


class InstanceLock:
    """``deployer.pid``: one deployer process at a time."""

    def __init__(self, home: Path, probe: SystemProbe) -> None:
        self.path = home / INSTANCE_LOCK
        self.probe = probe

    def acquire(self) -> None:
        mine = {"pid": os.getpid(), "pid_started": _started(self.probe, os.getpid())}
        if _create_exclusive(self.path, mine):
            return
        data = read_json(self.path) or {}
        pid = int(data.get("pid", 0) or 0)
        if pid and pid != os.getpid() and _alive(self.probe, pid, data.get("pid_started")):
            raise InstanceBusy(f"another deployer runs (pid {pid})")
        write_json(self.path, mine)

    def running_pid(self) -> int | None:
        data = read_json(self.path) or {}
        pid = int(data.get("pid", 0) or 0)
        return pid if _alive(self.probe, pid, data.get("pid_started")) else None

    def release(self) -> None:
        data = read_json(self.path) or {}
        if int(data.get("pid", 0) or 0) == os.getpid():
            self.path.unlink(missing_ok=True)
