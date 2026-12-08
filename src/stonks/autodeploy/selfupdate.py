"""The deployer updates itself (REQ-OPS-CD-35).

After a deploy succeeds, a change under ``src/stonks/autodeploy/`` hands
over to the deployer of the new release, but only once that copy passes its
self-check. The supervisor puts the previous ``deployer.json`` back when the
new one fails or crashes 3 times in 10 minutes. A change to the PowerShell
launchers is never applied by itself: the owner runs ``install.ps1``.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from stonks.autodeploy.contract import DEPLOYER_POINTER, DeployerPointer, ReleasePointer
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.rehearsal import venv_exe
from stonks.autodeploy.system import Shell

DEPLOYER_PATHS = ("src/stonks/autodeploy/",)
INSTALLER_PATHS = (
    "deploy/pc/install.ps1",
    "deploy/pc/supervisor.ps1",
    "deploy/pc/run-app.ps1",
    "deploy/pc/restart-app.ps1",
)
INSTALLER_WAITING_FILE = "installer_waiting.json"


def deployer_changed(paths: Iterable[str] | None) -> bool:
    """``None`` (no diff available) counts as changed."""
    if paths is None:
        return True
    return any(p.replace("\\", "/").startswith(DEPLOYER_PATHS) for p in paths)


def installer_changed(paths: Iterable[str] | None) -> bool:
    if paths is None:
        return False
    return any(p.replace("\\", "/") in INSTALLER_PATHS for p in paths)


class SelfUpdate:
    def __init__(self, home: Path, shell: Shell) -> None:
        self.home = home
        self.shell = shell

    def current(self) -> DeployerPointer | None:
        return read_model(self.home / DEPLOYER_POINTER, DeployerPointer)

    def check(self, release: ReleasePointer) -> tuple[bool, str]:
        python = venv_exe(Path(release.path), "python")
        result = self.shell.run(
            [str(python), "-m", "stonks.autodeploy", "self-check", "--home", str(self.home)],
            cwd=Path(release.path),
            timeout=120,
        )
        if result.ok:
            return True, ""
        return False, (result.stderr or result.stdout).strip()[-300:]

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

    def mark_installer_waiting(self, sha: str) -> None:
        write_json(self.home / INSTALLER_WAITING_FILE, {"sha": sha})

    def installer_waiting(self) -> bool:
        return (self.home / INSTALLER_WAITING_FILE).exists()
