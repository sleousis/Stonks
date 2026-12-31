"""The deployer updates itself (REQ-OPS-CD-35, CD-63).

After a deploy succeeds, a change under ``src/stonks/autodeploy/`` since the
commit the deployer itself runs hands over to the deployer of the new
release, but only once that copy passes its self-check. Between deploys the
deployer also catches up with the running release, once per release, so a
missed hand-over is made up. Every decision lands in ``selfupdate.json``
with a plain reason, and ``state.json`` carries it with a warning while the
deployer runs older code than the app. The supervisor puts the previous
``deployer.json`` back when the new one fails or crashes 3 times in 10
minutes. A change to the PowerShell launchers is never applied by itself:
the owner runs ``install.ps1``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Protocol

from stonks.autodeploy.contract import (
    DEPLOYER_POINTER,
    DEVCHECKOUT_SHA,
    DeployerPointer,
    ReleasePointer,
    SelfUpdateRecord,
    SelfUpdateResult,
    SelfUpdateStatus,
)
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.rehearsal import venv_exe
from stonks.autodeploy.system import Shell
from stonks.core.clock import SYSTEM_CLOCK

DEPLOYER_PATHS = ("src/stonks/autodeploy/",)
INSTALLER_PATHS = (
    "deploy/pc/install.ps1",
    "deploy/pc/supervisor.ps1",
    "deploy/pc/run-app.ps1",
    "deploy/pc/restart-app.ps1",
)
INSTALLER_WAITING_FILE = "installer_waiting.json"
SELF_UPDATE_FILE = "selfupdate.json"


class Diffs(Protocol):
    def changed_paths(self, old: str, new: str) -> list[str] | None: ...

    def is_ancestor(self, older: str, newer: str) -> bool | None: ...


def deployer_changed(paths: Iterable[str] | None) -> bool:
    """``None`` (no diff available) counts as changed."""
    if paths is None:
        return True
    return any(p.replace("\\", "/").startswith(DEPLOYER_PATHS) for p in paths)


def installer_changed(paths: Iterable[str] | None) -> bool:
    if paths is None:
        return False
    return any(p.replace("\\", "/") in INSTALLER_PATHS for p in paths)


def self_check_args(python: Path, home: Path) -> list[str]:
    """``--home`` is an option of the top-level parser, so it goes before
    the subcommand. After it, argparse exits 2 and no hand-over ever passed
    (the 2026-12-12 incident)."""
    return [str(python), "-m", "stonks.autodeploy", "--home", str(home), "self-check"]


class SelfUpdate:
    def __init__(self, home: Path, shell: Shell, now: Callable[[], datetime] | None = None) -> None:
        self.home = home
        self.shell = shell
        self.now = now or (lambda: SYSTEM_CLOCK.now())
        self._running: DeployerPointer | None = None
        self._running_read = False
        self._failed_check: SelfUpdateRecord | None = None

    def running(self) -> DeployerPointer | None:
        """The pointer this deployer process was started from, read once:
        ``install.ps1`` may rewrite ``deployer.json`` while it runs."""
        if not self._running_read:
            self._running = self.current()
            self._running_read = True
        return self._running

    def current(self) -> DeployerPointer | None:
        return read_model(self.home / DEPLOYER_POINTER, DeployerPointer)

    # ---- the hand-over ----------------------------------------------------------------

    def check(self, release: ReleasePointer) -> tuple[bool, str]:
        python = venv_exe(Path(release.path), "python")
        try:
            result = self.shell.run(
                self_check_args(python, self.home), cwd=Path(release.path), timeout=120
            )
        except Exception as exc:  # a missing venv is a failed check, never a crash
            return False, f"{type(exc).__name__}: {exc}"[-300:]
        if result.ok:
            return True, ""
        detail = (result.stderr or result.stdout).strip()[-300:]
        return False, detail or f"exit code {result.code}"

    def hand_over(self, release: ReleasePointer) -> tuple[bool, str]:
        """Self-check the new copy and point ``deployer.json`` at it, keeping
        the old pointer for the supervisor's fallback. ``True`` means the
        caller should exit with ``SELF_UPDATE_EXIT_CODE``."""
        ok, detail = self.check(release)
        if not ok:
            return False, f"the new deployer failed its self-check: {detail}"
        old = self.current()
        previous = (
            ReleasePointer(sha=old.sha, path=old.path)
            if old is not None and old.sha != release.sha
            else None
        )
        write_json(
            self.home / DEPLOYER_POINTER,
            DeployerPointer(sha=release.sha, path=release.path, previous=previous),
        )
        return True, ""

    def update_to(self, release: ReleasePointer, diffs: Diffs, running: str | None) -> bool:
        """Decide, record and maybe hand over to ``release``. ``running`` is
        the commit of the deployer process that decides. The diff base is
        that commit, never the app's previous release: the app can move on
        while the deployer stays behind. ``True``: exit for the supervisor."""
        if running is None:
            self.record_outcome(
                None, release.sha, "skipped", "deployer.json is missing: run install.ps1 once"
            )
            return False
        if running == release.sha:
            return False
        if release.sha == DEVCHECKOUT_SHA:
            self.record_outcome(
                running, release.sha, "skipped", "the dev checkout is never a deployer"
            )
            return False
        if diffs.is_ancestor(running, release.sha) is False:
            self.record_outcome(
                running,
                release.sha,
                "skipped",
                f"the deployer ({running[:7]}) is newer than this version",
            )
            return False
        if not deployer_changed(diffs.changed_paths(running, release.sha)):
            self.record_outcome(
                running, release.sha, "not_needed", "this version does not change the deployer"
            )
            return False
        ok, detail = self.hand_over(release)
        if ok:
            self.record_outcome(running, release.sha, "updated", None)
            return True
        self._failed_check = self.record_outcome(running, release.sha, "failed", detail)
        return False

    def take_failed_check(self) -> SelfUpdateRecord | None:
        """The hand-over that just failed its self-check, given out once so
        the agent can alert."""
        failed, self._failed_check = self._failed_check, None
        return failed

    # ---- the record -------------------------------------------------------------------

    def status(self) -> SelfUpdateStatus:
        return read_model(self.home / SELF_UPDATE_FILE, SelfUpdateStatus) or SelfUpdateStatus()

    def record_outcome(
        self,
        from_sha: str | None,
        to_sha: str,
        result: SelfUpdateResult,
        reason: str | None,
    ) -> SelfUpdateRecord:
        status = self.status()
        record = SelfUpdateRecord(
            at=self.now(), from_sha=from_sha, to_sha=to_sha, result=result, reason=reason
        )
        status.last = record
        if result == "updated":
            status.last_updated_at = record.at
        write_json(self.home / SELF_UPDATE_FILE, status)
        return record

    def catch_up(self, release: ReleasePointer | None, diffs: Diffs, running: str | None) -> bool:
        """Between deploys: move onto the running release's deployer when an
        earlier hand-over was missed. Tried once per release; a fallback by
        the supervisor after a hand-over is reported, never retried."""
        if release is None or running is None or release.sha in (running, DEVCHECKOUT_SHA):
            return False
        last = self.status().last
        if last is not None and last.to_sha == release.sha:
            if last.result == "updated":
                self.record_outcome(
                    running,
                    release.sha,
                    "failed",
                    f"the supervisor put back deployer {running[:7]} after the new one "
                    f"({release.sha[:7]}) failed to start; see logs/supervisor.log",
                )
            return False
        return self.update_to(release, diffs, running)

    def lag_warning(self, running: str | None, app_sha: str | None, diffs: Diffs) -> str | None:
        """A plain warning while the deployer runs code older than the app
        and its own code changed in between (REQ-OPS-CD-63)."""
        if running is None or app_sha is None or app_sha in (running, DEVCHECKOUT_SHA):
            return None
        if diffs.is_ancestor(running, app_sha) is False:
            return None  # the deployer is newer than the app (install.ps1)
        if not deployer_changed(diffs.changed_paths(running, app_sha)):
            return None
        last = self.status().last
        why = (
            f" The last self-update {last.result}: {last.reason}"
            if last is not None and last.result in ("failed", "skipped") and last.reason
            else ""
        )
        return (
            f"The deployer runs {running[:7]}, older than the app's {app_sha[:7]}, and the "
            f"deployer's code changed in between, so its fixes are not in use.{why}"
        )

    # ---- the installer ------------------------------------------------------------------

    def mark_installer_waiting(self, sha: str) -> None:
        write_json(self.home / INSTALLER_WAITING_FILE, {"sha": sha})

    def installer_waiting(self) -> bool:
        return (self.home / INSTALLER_WAITING_FILE).exists()
