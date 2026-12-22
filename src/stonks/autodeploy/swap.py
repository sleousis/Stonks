"""The swap: the hold file, the app's own drain, its exit by itself and the
release pointers (REQ-OPS-CD-10, CD-19, CD-54, CD-55).

Nothing here kills a process. A drain that does not reach ``drained`` is
lifted and the deploy deferred. An exit is over when the port is free and
the launcher says the process ended. Once the exit was asked for, the app is
never undrained (it refuses that too): an app that is slow to exit is left
to finish its own shutdown, and the launcher starts the release the
pointer names (review finding 7).
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from stonks.autodeploy.app_client import AppClient, AppRefused, AppUnavailable
from stonks.autodeploy.contract import (
    CURRENT_POINTER,
    HOLD_FILE,
    LAUNCHER_FILE,
    PREVIOUS_POINTER,
    STOP_FILE,
    DrainOrigin,
    DrainRequest,
    DrainStatus,
    LauncherStatus,
    ReleasePointer,
)
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.runner import AppRunner, RunnerError
from stonks.autodeploy.system import Clock, SystemProbe


@dataclass
class DrainOutcome:
    drained: bool
    status: DrainStatus | None = None
    reason: str | None = None


@dataclass
class ExitOutcome:
    exited: bool
    reason: str | None = None
    requested_at: datetime | None = None


def busy_text(status: DrainStatus | None) -> str:
    """What still runs, for the deferral notice ("lab run 'X' is still running")."""
    if status is None:
        return "the app did not finish its drain"
    if status.blockers:
        return "; ".join(b.label for b in status.blockers)
    busy = status.busy()
    if not busy:
        return f"the drain ended {status.state}"
    return "still running: " + ", ".join(item.label for item in busy)


class Pointers:
    def __init__(self, home: Path) -> None:
        self.home = home

    def current(self) -> ReleasePointer | None:
        return read_model(self.home / CURRENT_POINTER, ReleasePointer)

    def previous(self) -> ReleasePointer | None:
        return read_model(self.home / PREVIOUS_POINTER, ReleasePointer)

    def switch(self, new: ReleasePointer, old: ReleasePointer | None) -> None:
        """``previous.json`` first, then ``current.json``: a crash between
        the two leaves the old release current."""
        if old is not None and old.sha != new.sha:
            write_json(self.home / PREVIOUS_POINTER, old.model_copy(update={"await_release": None}))
        write_json(self.home / CURRENT_POINTER, new)

    def set_current(self, pointer: ReleasePointer) -> None:
        write_json(self.home / CURRENT_POINTER, pointer)

    def clear(self) -> None:
        """No release runs: the dev checkout serves again (CD-36)."""
        (self.home / CURRENT_POINTER).unlink(missing_ok=True)
        (self.home / PREVIOUS_POINTER).unlink(missing_ok=True)


class Swapper:
    def __init__(
        self,
        *,
        home: Path,
        app: AppClient,
        runner: AppRunner,
        probe: SystemProbe,
        clock: Clock,
        host: str,
        port: int,
        deadline_s: int,
        expiry_s: int,
        exit_wait_s: int,
    ) -> None:
        self.home = home
        self.app = app
        self.runner = runner
        self.probe = probe
        self.clock = clock
        self.host = host
        self.port = port
        self.deadline_s = deadline_s
        self.expiry_s = expiry_s
        self.exit_wait_s = exit_wait_s
        self.pointers = Pointers(home)

    # ---- launcher files ---------------------------------------------------------

    def hold_on(self) -> None:
        path = self.home / HOLD_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.clock.now().isoformat(), encoding="utf-8")

    def hold_off(self) -> None:
        (self.home / HOLD_FILE).unlink(missing_ok=True)

    def stop_on(self, reason: str) -> None:
        path = self.home / STOP_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(reason, encoding="utf-8")

    def stop_off(self) -> None:
        (self.home / STOP_FILE).unlink(missing_ok=True)

    def stopped(self) -> bool:
        return (self.home / STOP_FILE).exists()

    def launcher(self) -> LauncherStatus | None:
        return read_model(self.home / LAUNCHER_FILE, LauncherStatus)

    # ---- drain ----------------------------------------------------------------

    def drain(
        self,
        *,
        reason: str,
        deploy_id: str | None,
        origin: DrainOrigin = "deploy",
        long_jobs: str | None = None,
    ) -> DrainOutcome:
        """Ask the app to drain and wait for ``drained``. On the deadline the
        app lifts the drain itself; the deployer stops waiting a minute later
        and cancels it to be sure."""
        request = DrainRequest(
            origin=origin,
            reason=reason,
            deadline_s=self.deadline_s,
            expiry_s=self.expiry_s,
            deploy_id=deploy_id,
            long_jobs=long_jobs,  # type: ignore[arg-type]
        )
        try:
            status = self.app.drain(request)
        except AppRefused as exc:
            return DrainOutcome(False, exc.status, str(exc) or busy_text(exc.status))
        except AppUnavailable as exc:
            return DrainOutcome(False, None, str(exc))
        waited = 0.0
        misses = 0
        while True:
            if status.state == "drained":
                return DrainOutcome(True, status)
            if status.state == "exiting":
                # An earlier exit request it has not finished: it cannot be
                # undrained any more, and waiting here changes nothing.
                return DrainOutcome(False, status, "the app is still shutting down")
            if status.state in ("cancelled", "expired", "refused"):
                return DrainOutcome(False, status, busy_text(status))
            if waited >= self.deadline_s + 60:
                self.undrain("the deployer stopped waiting")
                return DrainOutcome(False, status, busy_text(status))
            self.clock.sleep(2)
            waited += 2
            try:
                latest = self.app.drain_status()
                misses = 0
            except (AppUnavailable, AppRefused):
                misses += 1
                if misses >= 30:
                    return DrainOutcome(False, status, "the app stopped answering during its drain")
                continue
            if latest is None:
                return DrainOutcome(False, status, "the app lost its drain")
            status = latest

    def undrain(self, reason: str) -> None:
        """Lift a drain that has not reached ``exiting``. Never raises: an app
        that is gone or refuses (it is exiting) needs nothing lifted."""
        with contextlib.suppress(AppUnavailable, AppRefused):
            self.app.drain_cancel(reason)

    # ---- exit -------------------------------------------------------------------

    def port_free(self) -> bool:
        return not self.probe.port_in_use(self.host, self.port)

    def wait_port_free(self, seconds: float) -> bool:
        waited = 0.0
        while not self.port_free():
            if waited >= seconds:
                return False
            self.clock.sleep(1)
            waited += 1
        return True

    def process_gone(self) -> bool:
        """The app's process ended: its port is free and its launcher, which
        waits for the process, no longer says it runs. The port alone is free
        while the app still closes its stores."""
        if not self.port_free():
            return False
        launcher = self.launcher()
        return launcher is None or launcher.phase not in ("db_init", "serving")

    def _wait_gone(self, seconds: float) -> bool:
        waited = 0.0
        while not self.process_gone():
            if waited >= seconds:
                return False
            self.clock.sleep(1)
            waited += 1
        return True

    def exit_and_wait(self) -> ExitOutcome:
        """The drained app exits by itself (code 75). ``hold`` goes on just
        before the request (finding 21), so the launcher waits for the new
        pointer. Never killed and never undrained once asked: still alive
        after ``exit_wait_s``, the deploy is put off and the app finishes its
        own shutdown; the launcher then starts the release still current."""
        requested = self.clock.now()
        self.hold_on()
        try:
            self.app.drain_exit()
        except AppRefused as exc:
            self.hold_off()
            return ExitOutcome(False, f"the app refused to exit: {exc}", requested)
        except AppUnavailable:
            pass  # it may already be on its way out
        if self._wait_gone(self.exit_wait_s):
            return ExitOutcome(True, None, requested)
        return ExitOutcome(
            False,
            f"the app was still running {self.exit_wait_s} s after the exit request",
            requested,
        )

    def start_if_needed(self) -> None:
        """With ``hold`` gone the launcher loop starts the app by itself.
        A launcher that is not running is started, unless the owner stopped
        the app on purpose (its last exit code was 0) or ``stop`` is set
        (finding 4)."""
        if self.stopped():
            return
        launcher = self.launcher()
        if launcher is not None and launcher.phase == "exited" and launcher.last_exit_code == 0:
            return
        try:
            if not self.runner.running():
                self.runner.start()
        except RunnerError:
            pass
