"""A deployer wired to fakes: the pipeline and the agent over a scratch
deploy home, a fake app with its launcher, a fake mirror and builder."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from stonks.autodeploy.agent import Agent, Parts
from stonks.autodeploy.contract import (
    CURRENT_POINTER,
    LAUNCHER_FILE,
    LauncherStatus,
    Migrations,
    ReleaseInfo,
    ReleasePointer,
)
from stonks.autodeploy.control import DeployLock, Inbox, PauseSwitch
from stonks.autodeploy.files import write_json
from stonks.autodeploy.gate import HealthGate
from stonks.autodeploy.github import CheckRun
from stonks.autodeploy.history import History
from stonks.autodeploy.journal import Journal
from stonks.autodeploy.notices import Notifier
from stonks.autodeploy.pipeline import Pipeline
from stonks.autodeploy.rehearsal import RehearsalResult
from stonks.autodeploy.release import BuildFailed, CommitDetails
from stonks.autodeploy.rollback import Rollback
from stonks.autodeploy.selfupdate import SelfUpdate
from stonks.autodeploy.settings import DeploySettings
from stonks.autodeploy.swap import Swapper
from stonks.autodeploy.system import Machine

from .fakes import FakeApp, FakeClock, FakeHttp, FakeProbe, FakeRunner, FakeShell

OLD = "a" * 40
NEW = "b" * 40
NEWER = "c" * 40
NEWEST = "d" * 40


class FakeMirror:
    def __init__(self) -> None:
        self.titles: dict[str, tuple[str, int | None]] = {}
        self.paths: dict[tuple[str, str], list[str]] = {}
        self.order: list[str] = []  # oldest first
        self.fetches = 0

    def fetch(self) -> None:
        self.fetches += 1

    def has(self, sha: str) -> bool:
        return sha in self.order

    def details(self, sha: str) -> CommitDetails:
        title, pr = self.titles.get(sha, (f"change {sha[:4]}", 100))
        return CommitDetails(sha=sha, title=title, pr=pr, committed_at=None)

    def is_ancestor(self, older: str, newer: str) -> bool | None:
        if older not in self.order or newer not in self.order:
            return None
        return self.order.index(older) <= self.order.index(newer)

    def changed_paths(self, old: str, new: str) -> list[str] | None:
        if old not in self.order:
            return None
        return self.paths.get((old, new), ["src/stonks/app/x.py"])

    def between(self, old: str | None, new: str, limit: int = 20) -> list[str]:
        end = self.order.index(new)
        start = self.order.index(old) + 1 if old in self.order else 0
        return list(reversed(self.order[start : end + 1]))[:limit]


class FakeBuilder:
    def __init__(self, home: Path, clock: FakeClock) -> None:
        self.home = home
        self.clock = clock
        self.migrations: dict[str, Migrations] = {}
        self.fail: set[str] = set()
        self.builds: list[str] = []
        self.pruned: list[tuple[set[str], int]] = []

    def path_for(self, sha: str) -> Path:
        return self.home / "releases" / sha

    def build(self, sha: str) -> ReleaseInfo:
        self.builds.append(sha)
        if sha in self.fail:
            raise BuildFailed("uv sync failed: no network")
        self.path_for(sha).mkdir(parents=True, exist_ok=True)
        return ReleaseInfo(
            sha=sha,
            pr=100,
            title=f"change {sha[:4]}",
            built_at=self.clock.now(),
            migrations=self.migrations.get(sha, Migrations(state=["001_init"], lake=["001_init"])),
        )

    def pointer(self, info: ReleaseInfo) -> ReleasePointer:
        return ReleasePointer(
            sha=info.sha,
            path=str(self.path_for(info.sha)),
            migrations=info.migrations,
            pr=info.pr,
            title=info.title,
        )

    def prune(self, keep: set[str], keep_count: int) -> list[str]:
        self.pruned.append((keep, keep_count))
        return []


class FakeRehearsal:
    def __init__(self) -> None:
        self.fail: dict[str, str] = {}
        self.runs: list[str] = []

    def run(self, release: Path, sha: str) -> RehearsalResult:
        self.runs.append(sha)
        if sha in self.fail:
            return RehearsalResult(False, self.fail[sha])
        return RehearsalResult(True)


class FakeRemote:
    def __init__(self) -> None:
        self.value = OLD
        self.calls = 0

    def head(self) -> str:
        self.calls += 1
        return self.value


class FakeChecks:
    def __init__(self) -> None:
        self.by_sha: dict[str, dict[str, str]] = {}

    def set(self, sha: str, **states: str) -> None:
        self.by_sha[sha] = states

    def green(self, sha: str) -> None:
        self.set(sha, test="success", ui="success", e2e="success")

    def runs(self, sha: str) -> dict[str, CheckRun]:
        out: dict[str, CheckRun] = {}
        for name, state in self.by_sha.get(sha, {}).items():
            if state == "pending":
                out[name] = CheckRun(name, "in_progress", None)
            else:
                out[name] = CheckRun(name, "completed", state)
        return out


@dataclass
class Harness:
    home: Path
    settings: DeploySettings
    clock: FakeClock
    probe: FakeProbe
    shell: FakeShell
    http: FakeHttp
    app: FakeApp
    runner: FakeRunner
    mirror: FakeMirror
    builder: FakeBuilder
    rehearsal: FakeRehearsal
    remote: FakeRemote
    checks: FakeChecks
    pipeline: Pipeline
    swapper: Swapper
    history: History
    journal: Journal
    notifier: Notifier
    lock: DeployLock
    parts: Parts | None = None
    phases: list[str] = field(default_factory=list)

    def agent(self) -> Agent:
        assert self.parts is not None
        return Agent(self.parts)

    def current(self) -> ReleasePointer | None:
        return self.swapper.pointers.current()

    def results(self) -> list[str]:
        return [r.result for r in reversed(self.history.recent(100))]


def make_harness(tmp_path: Path, **overrides) -> Harness:
    home = tmp_path / "home"
    home.mkdir()
    env_file = tmp_path / "app.env"
    env_file.write_text(
        "STONKS_DEPLOY_TOKEN=secret-token\nSTONKS_TELEGRAM_BOT_TOKEN=bot-secret\n", encoding="utf-8"
    )
    settings = DeploySettings(
        env_file=env_file,
        data_dir=tmp_path / "data",
        heavy_lock=tmp_path / "heavy.lock",
        **overrides,
    )
    clock = FakeClock()
    probe = FakeProbe()
    shell = FakeShell()
    http = FakeHttp()
    app = FakeApp(home, clock, probe, sha=OLD)
    runner = FakeRunner()
    mirror = FakeMirror()
    mirror.order = [OLD, NEW, NEWER, NEWEST]
    builder = FakeBuilder(home, clock)
    rehearsal = FakeRehearsal()
    # The old release runs.
    old = ReleasePointer(
        sha=OLD,
        path=str(home / "releases" / OLD),
        migrations=Migrations(state=["001_init"], lake=["001_init"]),
    )
    write_json(home / CURRENT_POINTER, old)
    write_json(
        home / LAUNCHER_FILE,
        LauncherStatus(phase="serving", sha=OLD, start_count=1, at=clock.now()),
    )
    swapper = Swapper(
        home=home,
        app=app,  # type: ignore[arg-type]
        runner=runner,
        probe=probe,
        clock=clock,
        host="127.0.0.1",
        port=8001,
        deadline_s=settings.drain_deadline_seconds,
        expiry_s=settings.drain_expiry_seconds,
        exit_wait_s=settings.exit_wait_seconds,
    )
    gate = HealthGate(
        app=app,  # type: ignore[arg-type]
        clock=clock,
        launcher=swapper.launcher,
        db_init_timeout_s=settings.db_init_timeout_seconds,
        health_timeout_s=settings.health_timeout_seconds,
        stable_s=settings.gate_stable_seconds,
    )
    notifier = Notifier(
        home=home,
        app=app,
        http=http,
        env=lambda: {"STONKS_TELEGRAM_BOT_TOKEN": "bot-secret"},
        now=clock.now,
    )  # type: ignore[arg-type]
    history = History(home)
    journal = Journal(home)
    lock = DeployLock(home, probe, timedelta(hours=2))
    selfupdate = SelfUpdate(home, shell)
    pipeline = Pipeline(
        home=home,
        settings=settings,
        clock=clock,
        probe=probe,
        mirror=mirror,  # type: ignore[arg-type]
        builder=builder,  # type: ignore[arg-type]
        rehearsal=rehearsal,  # type: ignore[arg-type]
        app=app,  # type: ignore[arg-type]
        swapper=swapper,
        gate=gate,
        rollback=Rollback(swapper=swapper, gate=gate),
        notifier=notifier,
        history=history,
        journal=journal,
        lock=lock,
        selfupdate=selfupdate,
    )
    remote = FakeRemote()
    checks = FakeChecks()
    h = Harness(
        home=home,
        settings=settings,
        clock=clock,
        probe=probe,
        shell=shell,
        http=http,
        app=app,
        runner=runner,
        mirror=mirror,
        builder=builder,
        rehearsal=rehearsal,
        remote=remote,
        checks=checks,
        pipeline=pipeline,
        swapper=swapper,
        history=history,
        journal=journal,
        notifier=notifier,
        lock=lock,
    )
    h.parts = Parts(
        home=home,
        settings=settings,
        machine=Machine(clock=clock, shell=shell, probe=probe),
        http=http,
        remote=remote,  # type: ignore[arg-type]
        checks=checks,  # type: ignore[arg-type]
        mirror=mirror,  # type: ignore[arg-type]
        app=app,  # type: ignore[arg-type]
        runner=runner,
        swapper=swapper,
        notifier=notifier,
        history=history,
        journal=journal,
        lock=lock,
        pause=PauseSwitch(home),
        inbox=Inbox(home),
        selfupdate=selfupdate,
        pipeline=pipeline,
    )
    return h
