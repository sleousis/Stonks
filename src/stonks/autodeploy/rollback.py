"""Rollback and failed-down (REQ-OPS-CD-21, CD-22, CD-23).

Without a new migration the previous release is started and gated the same
way. After a migration the app is left stopped: an older release is never
started on a migrated store and no backup is restored by itself. Restore
and roll back is one owner command with a typed phrase.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from stonks.autodeploy.app_client import AppRefused, AppUnavailable
from stonks.autodeploy.contract import RESTORE_PHRASE, ReleasePointer
from stonks.autodeploy.gate import GateResult, HealthGate
from stonks.autodeploy.rehearsal import venv_exe
from stonks.autodeploy.runner import RunnerError
from stonks.autodeploy.snapshot import (
    SnapshotFailed,
    is_state_snapshot,
    restore_state_snapshot,
)
from stonks.autodeploy.swap import Swapper
from stonks.autodeploy.system import Shell

_STATE = "state.sqlite"


@dataclass
class StopOutcome:
    stopped: bool
    reason: str | None = None
    #: failed-down left a release that still serves running (finding 9).
    kept: bool = False


class Rollback:
    def __init__(self, *, swapper: Swapper, gate: HealthGate) -> None:
        self.swapper = swapper
        self.gate = gate

    def _stop_failed_release(self, deploy_id: str) -> StopOutcome:
        """The failed release is stopped through its own drain (it resumed
        nothing yet, CD-62). One that does not answer is crashing: the
        ``hold`` file keeps the launcher from starting it again."""
        swapper = self.swapper
        if swapper.app.health():
            outcome = swapper.drain(reason="roll back a failed update", deploy_id=deploy_id)
            if not outcome.drained:
                return StopOutcome(False, outcome.reason)
            exited = swapper.exit_and_wait()
            if not exited.exited:
                return StopOutcome(False, exited.reason)
            return StopOutcome(True)
        if swapper.wait_port_free(swapper.exit_wait_s):
            return StopOutcome(True)
        return StopOutcome(False, "the failed release holds the port and does not answer")

    def serves(self, release: ReleasePointer) -> bool:
        """The app answers health and reports ``release`` as its own sha,
        and the launcher (when it reports) serves that release. Such an app
        needs no restart to run ``release``."""
        swapper = self.swapper
        if not swapper.app.health():
            return False
        ready = None
        with contextlib.suppress(AppUnavailable, AppRefused):
            ready = swapper.app.readiness()
        if ready is None or ready.sha != release.sha:
            return False
        launcher = swapper.launcher()
        return launcher is None or (launcher.phase == "serving" and launcher.sha == release.sha)

    def to_previous(
        self, failed: ReleasePointer, previous: ReleasePointer, deploy_id: str
    ) -> GateResult:
        swapper = self.swapper
        if self.serves(previous):
            # The failed release never started (the app kept serving this
            # one): moving the pointers back is the whole rollback. Draining
            # it would only take a healthy app down.
            swapper.pointers.set_current(previous.model_copy(update={"await_release": None}))
            swapper.hold_off()
            return GateResult(True, healthy_at=swapper.clock.now(), already_serving=True)
        before = swapper.launcher()
        swapper.hold_on()
        stopped = self._stop_failed_release(deploy_id)
        if not stopped.stopped:
            swapper.hold_off()
            return GateResult(False, f"could not stop the failed release: {stopped.reason}")
        swapper.pointers.set_current(previous.model_copy(update={"await_release": deploy_id}))
        swapper.hold_off()
        swapper.start_if_needed()
        return self.gate.run(previous, None, baseline_starts=before.start_count if before else None)

    def to_checkout(self, deploy_id: str) -> GateResult:
        """The first release failed its gate and changed no database: the
        dev checkout it replaced serves again (CD-36). The failed release
        leaves through its own drain first, so two apps never share the
        stores. The app's old task comes back before the pointers go."""
        swapper = self.swapper
        swapper.hold_on()
        try:
            stopped = self._stop_failed_release(deploy_id)
            if not stopped.stopped or not swapper.process_gone():
                why = stopped.reason or "its process still runs"
                return GateResult(False, f"could not stop the failed release: {why}")
            try:
                swapper.runner.restore_original()
                swapper.pointers.clear()
                swapper.runner.start()
            except RunnerError as exc:
                return GateResult(False, str(exc))
        finally:
            swapper.hold_off()
        waited, limit = 0.0, self.gate.db_init_timeout + self.gate.health_timeout
        while not swapper.app.health():
            if waited >= limit:
                return GateResult(False, f"the dev checkout did not answer within {limit} s")
            swapper.clock.sleep(2)
            waited += 2
        return GateResult(True, healthy_at=swapper.clock.now())

    def again(self, failed: ReleasePointer, previous: ReleasePointer, deploy_id: str) -> GateResult:
        """Another try after a rollback whose previous release failed its
        gate too. When the launcher already runs the previous release, only
        the gate runs; otherwise the whole rollback does."""
        swapper = self.swapper
        launcher, current = swapper.launcher(), swapper.pointers.current()
        if (
            launcher is not None
            and current is not None
            and launcher.sha == current.sha == previous.sha
            and launcher.phase in ("db_init", "serving")
        ):
            swapper.start_if_needed()  # a status file from before a reboot
            return self.gate.run(previous, None, baseline_starts=launcher.start_count - 1)
        return self.to_previous(failed, previous, deploy_id)

    def fail_down(self, reason: str, deploy_id: str, *, stable_s: float = 60.0) -> StopOutcome:
        """After a migration nothing older may start. A release that keeps
        answering health for ``stable_s`` is kept running: stopping it would
        only take the app down (finding 9). Otherwise the ``stop`` file holds
        the launcher without a time limit, a release still serving is drained
        and exits, and this waits until the launcher says it waits behind
        ``stop``, so a crash loop really ended."""
        swapper = self.swapper
        swapper.hold_off()

        def starts() -> int | None:
            launcher = swapper.launcher()
            return launcher.start_count if launcher is not None else None

        first = starts()
        waited = 0.0
        stable = swapper.app.health()
        while stable and waited < stable_s:
            swapper.clock.sleep(2)
            waited += 2
            # Restarted by its launcher in the meantime: a crash loop, not stable.
            stable = swapper.app.health() and starts() == first
        if stable:
            return StopOutcome(False, "the release still serves", kept=True)
        swapper.stop_on(reason)
        if swapper.app.health():
            return self._stop_failed_release(deploy_id)
        waited = 0.0
        while waited < swapper.exit_wait_s:
            launcher = swapper.launcher()
            if launcher is not None and launcher.phase == "waiting_stop":
                return StopOutcome(True)
            if swapper.port_free() and launcher is not None and launcher.phase != "serving":
                return StopOutcome(True)
            swapper.clock.sleep(2)
            waited += 2
        return StopOutcome(swapper.port_free(), "the launcher did not report waiting_stop")


#: The safety step as a file of this release. The previous one may be older
#: than it, so its Python runs this file.
_SECURE_STEP = Path(__file__).resolve().parents[1] / "ops" / "secure_restored.py"


def _secure_copy(
    copy: Path,
    *,
    shell: Shell,
    previous: ReleasePointer,
    backup_id: str,
    data_dir: Path,
    env: dict[str, str],
) -> None:
    """What every restore does to the state DB it puts back
    (``stonks.ops.after_restore``), on ``copy`` and with the previous
    release's code. Raises :class:`SnapshotFailed` when it did not finish."""
    result = shell.run(
        [
            str(venv_exe(Path(previous.path), "python")),
            "-P",  # the step's own folder must not shadow other modules
            str(_SECURE_STEP),
            "--state",
            str(copy),
            "--replaced",
            str(data_dir / _STATE),
            "--data-dir",
            str(data_dir),
            "--backup-id",
            backup_id,
        ],
        cwd=Path(previous.path),
        env=env,
        timeout=1800,
    )
    if not result.ok:
        raise SnapshotFailed(
            "the snapshot could not be made safe to start on, so the data stays as it was: "
            + result.stderr.strip()[-300:]
        )


def restore_and_roll_back(
    *,
    shell: Shell,
    swapper: Swapper,
    gate: HealthGate,
    previous: ReleasePointer,
    backup_id: str,
    phrase: str,
    data_dir: Path,
    env: dict[str, str],
    deploy_id: str,
) -> GateResult:
    """The owner's way out of failed-down (CD-23): the previous release's
    own ``stonks backup restore`` puts the backup back (the current data is
    moved aside, not deleted), then the previous release starts and is
    gated. A state snapshot goes through the same safety step, run by that
    release too (:func:`_secure_copy`). Refused without the typed phrase or
    while the app serves."""
    if phrase != RESTORE_PHRASE:
        return GateResult(False, f"type {RESTORE_PHRASE} exactly to restore and roll back")
    if swapper.app.health() or not swapper.port_free():
        return GateResult(False, "the app is running; restore only while it is stopped")
    swapper.hold_on()
    try:
        if is_state_snapshot(backup_id):
            # The deploy's own state snapshot (only state migrations ran).
            try:
                restore_state_snapshot(
                    swapper.home / "snapshots",
                    backup_id,
                    data_dir / _STATE,
                    swapper.clock.now(),
                    secure=partial(
                        _secure_copy,
                        shell=shell,
                        previous=previous,
                        backup_id=backup_id,
                        data_dir=data_dir,
                        env=env,
                    ),
                )
            except (SnapshotFailed, OSError) as exc:
                return GateResult(False, f"the restore failed: {exc}")
        else:
            stonks = venv_exe(Path(previous.path), "stonks")
            result = shell.run(
                [
                    str(stonks),
                    "backup",
                    "restore",
                    backup_id,
                    "--data-dir",
                    str(data_dir),
                    "--force",
                ],
                cwd=Path(previous.path),
                env=env,
                timeout=6 * 3600,
            )
            if not result.ok:
                return GateResult(False, f"the restore failed: {result.stderr.strip()[-300:]}")
        before = swapper.launcher()
        swapper.pointers.set_current(previous.model_copy(update={"await_release": deploy_id}))
        swapper.stop_off()
    finally:
        swapper.hold_off()
    swapper.start_if_needed()
    return gate.run(previous, None, baseline_starts=before.start_count if before else None)
