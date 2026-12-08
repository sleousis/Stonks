"""A deploy under the Compose runner, end to end over fakes (containers plan
section 6, REQ-OPS-CD-63): drain, back up, stop the drained container
(never ``drain/exit``, never a kill), migrate and start the new image, gate,
release."""

from __future__ import annotations

from pathlib import Path

from stonks.autodeploy.agent import build_parts
from stonks.autodeploy.contract import (
    CURRENT_POINTER,
    HOLD_FILE,
    LAUNCHER_FILE,
    STOP_FILE,
    LauncherStatus,
    Migrations,
    ReleasePointer,
)
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.pipeline import Deferred, DeployRequest, Done
from stonks.autodeploy.rehearsal_container import ContainerRehearsal
from stonks.autodeploy.release_image import ImageReleaseSource
from stonks.autodeploy.runner import AppRunner, RunnerError, ScheduledTaskRunner
from stonks.autodeploy.runner_compose import ComposeRunner
from stonks.autodeploy.settings import DeploySettings
from stonks.autodeploy.system import Machine

from .fakes import FakeApp, FakeClock, FakeProbe, FakeShell, ReleaseBehaviour
from .harness import NEW, OLD, make_harness

STATE_MIGRATION = Migrations(state=["001_init", "078_drain"], lake=["001_init"])


class FakeComposeRunner(AppRunner):
    """Like ComposeRunner: start brings the current pointer's release up
    (after its migrations), ``stop_drained`` stops the container."""

    exits_by_itself = False

    def __init__(self, app: FakeApp, home: Path, clock: FakeClock) -> None:
        self.app = app
        self.home = home
        self.clock = clock
        self.stop_fails = False
        self.stops = 0
        self.holds: list[str] = []

    def running(self) -> bool:
        return self.app.up

    def start(self) -> None:
        if (self.home / STOP_FILE).exists():
            raise RunnerError("control/stop is set")
        pointer = read_model(self.home / CURRENT_POINTER, ReleasePointer)
        assert pointer is not None
        before = read_model(self.home / LAUNCHER_FILE, LauncherStatus)
        count = (before.start_count if before else 0) + 1
        behaviour = self.app.behaviours.get(pointer.sha, ReleaseBehaviour())
        self.app.events.append(f"compose up {pointer.sha[:7]}")
        if behaviour.mode == "crash":
            write_json(
                self.home / LAUNCHER_FILE,
                LauncherStatus(
                    phase="exited",
                    sha=pointer.sha,
                    start_count=count,
                    last_exit_code=1,
                    at=self.clock.now(),
                ),
            )
            raise RunnerError("compose up failed: unhealthy")
        self.app.up = True
        self.app.current_drain = None
        self.app.sha = pointer.sha
        self.app.migrations = behaviour.migrations or pointer.migrations
        write_json(
            self.home / LAUNCHER_FILE,
            LauncherStatus(
                phase="serving", sha=pointer.sha, start_count=count, at=self.clock.now()
            ),
        )

    def stop_drained(self) -> None:
        self.app.events.append("compose stop")
        if self.stop_fails:
            raise RunnerError("compose stop failed: timed out")
        self.stops += 1
        self.app.up = False

    def hold_down(self, reason: str) -> None:
        self.holds.append(reason)
        self.app.up = False

    def force_stop(self, reason: str) -> None:  # pragma: no cover - must never run
        raise AssertionError("the Compose runner is never force stopped")


def _compose_harness(tmp_path: Path):
    h = make_harness(tmp_path, runner="compose")
    runner = FakeComposeRunner(h.app, h.home, h.clock)
    h.app.launcher_enabled = False
    h.swapper.runner = runner
    return h, runner


def _done(outcome) -> Done:
    assert isinstance(outcome, Done), outcome
    return outcome


def test_compose_deploy_stops_the_drained_app_and_never_asks_it_to_exit(tmp_path: Path) -> None:
    h, runner = _compose_harness(tmp_path)
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "deployed"
    events = h.app.events
    assert "exit requested" not in events
    assert events.index("drain deploy long_jobs=wait") < events.index("compose stop")
    assert events.index("compose stop") < events.index(f"compose up {NEW[:7]}")
    assert events.index(f"compose up {NEW[:7]}") < events.index("release")
    assert runner.stops == 1
    current = h.current()
    assert current is not None and current.sha == NEW and current.await_release is None
    assert not (h.home / HOLD_FILE).exists()


def test_compose_stop_failure_lifts_the_drain_and_defers(tmp_path: Path) -> None:
    """Fix 6: no force stop; the app goes on serving the old release."""
    h, runner = _compose_harness(tmp_path)
    runner.stop_fails = True
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred)
    assert "did not stop" in outcome.reason
    assert "drain cancel" in h.app.events
    assert h.app.up and h.app.sha == OLD
    current = h.current()
    assert current is not None and current.sha == OLD
    assert not (h.home / HOLD_FILE).exists()


def test_compose_state_migration_takes_the_app_backup(tmp_path: Path) -> None:
    """The state DB is inside the distro: the native snapshot cannot reach
    it, so the app's own backup runs inside the drain."""
    h, _ = _compose_harness(tmp_path)
    h.builder.migrations[NEW] = STATE_MIGRATION
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.backup_id == "b-20261206-1200"
    assert h.app.events.index("backup drain=d1") < h.app.events.index("compose stop")
    assert not (h.home / "snapshots").exists()


def test_compose_gate_failure_without_migration_starts_the_previous_image(
    tmp_path: Path,
) -> None:
    h, _ = _compose_harness(tmp_path)
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="crash")
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "rolled_back"
    assert h.app.events.index(f"compose up {NEW[:7]}") < h.app.events.index(f"compose up {OLD[:7]}")
    current = h.current()
    assert current is not None and current.sha == OLD
    assert h.app.up and h.app.sha == OLD


def test_compose_crash_after_a_migration_is_held_down(tmp_path: Path) -> None:
    """Docker's restart policy ignores ``control/stop``: the runner stops a
    crashing container after a migration (failed-down)."""
    h, runner = _compose_harness(tmp_path)
    h.builder.migrations[NEW] = STATE_MIGRATION
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="crash")
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "failed_down"
    assert runner.holds
    assert (h.home / STOP_FILE).exists()
    assert not h.app.up


def test_native_cutover_is_refused_under_compose(tmp_path: Path) -> None:
    h, _ = _compose_harness(tmp_path)
    outcome = h.pipeline.cutover(NEW, "owner", "move")
    assert isinstance(outcome, Deferred) and outcome.hard
    assert "pc-compose-cutover" in outcome.reason


def test_build_parts_picks_the_runner_from_settings(tmp_path: Path) -> None:
    clock = FakeClock()
    machine = Machine(clock=clock, shell=FakeShell(), probe=FakeProbe())
    compose = build_parts(tmp_path, DeploySettings(runner="compose"), machine=machine)
    assert isinstance(compose.runner, ComposeRunner)
    assert isinstance(compose.pipeline.builder, ImageReleaseSource)
    assert isinstance(compose.pipeline.rehearsal, ContainerRehearsal)
    task = build_parts(tmp_path, DeploySettings(), machine=machine)
    assert isinstance(task.runner, ScheduledTaskRunner)
    assert task.runner.home == tmp_path


def test_changed_compose_files_leave_a_note(tmp_path: Path) -> None:
    """The image does not carry the compose files: the owner pulls them."""
    h, _ = _compose_harness(tmp_path)
    h.mirror.paths[(OLD, NEW)] = ["deploy/compose.pc.yaml", "src/stonks/app/x.py"]
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert any("compose files changed" in note for note in done.notes)
