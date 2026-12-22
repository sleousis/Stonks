"""One-command upgrade of a local PC install without the deployer
(REQ-OPS-DEP-18, docs/deploy.md "5. Upgrade").

    uv run python -m tools.upgrade --to v1.2.0 --server http://127.0.0.1:8001

It follows the order of REQ-OPS-DEP-16:

1. Drain the app (``stonks ops drain``): the backfill parks after its batch
   and goes on by itself after the restart, and the drain refuses while the
   intraday engine runs or a live book has tickets in its submit window.
2. Stop the app (``--stop``, by default ``Stop-Service StonksApp``).
3. Take a verified backup with nothing pruned (``stonks backup backup
   --no-prune``) into the ``upgrades`` folder beside the backups. The
   nightly retention never looks there, so the backup stays until you
   remove it after the new version has run through a full trading day.
4. ``git checkout`` the new tag, ``uv sync --frozen`` (with each ``--extra``
   you name: extras not named are removed), ``stonks db init``.
5. Start the app (``--start``) and wait up to 180 s for ``/api/health``.

When any step after the backup fails, or health does not answer in time, it
goes back: stop, check out the previous tag, ``uv sync --frozen``, restore
the backup over the live data (the data it replaces is moved aside, never
deleted), start and check health again. The exit code says how it ended:
0 upgraded, 1 refused or stopped before anything changed, 2 rolled back,
3 the rollback failed too.

Every command runs without a console window. Needs ``STONKS_CLI_TOKEN`` (an
admin's personal API token) for the drain, and the same ``STONKS_DATA_DIR``
the app uses.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

#: How long the new version (and the rollback) may take to answer health.
HEALTH_TIMEOUT_S = 180.0
HEALTH_POLL_S = 3.0
DEFAULT_SERVER = "http://127.0.0.1:8001"
DEFAULT_STOP = ["powershell", "-NoProfile", "-NonInteractive", "-Command", "Stop-Service StonksApp"]
DEFAULT_START = [
    "powershell",
    "-NoProfile",
    "-NonInteractive",
    "-Command",
    "Start-Service StonksApp",
]
#: Beside the backups, out of the retention's reach.
UPGRADES_FOLDER = "upgrades"

_NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW

Outcome = Literal["upgraded", "refused", "rolled_back", "rollback_failed"]
EXIT_CODES: dict[Outcome, int] = {
    "upgraded": 0,
    "refused": 1,
    "rolled_back": 2,
    "rollback_failed": 3,
}


@dataclass(frozen=True)
class Result:
    code: int
    output: str = ""


class Runner(Protocol):
    """Runs one command and returns its exit code and output (a seam for tests)."""

    def __call__(self, cmd: Sequence[str]) -> Result: ...


@dataclass
class UpgradeConfig:
    target: str
    server: str = DEFAULT_SERVER
    stop: list[str] = field(default_factory=lambda: list(DEFAULT_STOP))
    start: list[str] = field(default_factory=lambda: list(DEFAULT_START))
    #: Where the backup goes. None: ``<backup dir>/upgrades`` as the CLI
    #: resolves it, passed as ``--dest`` only when set.
    backup_dir: Path | None = None
    fetch: bool = True
    health_timeout_s: float = HEALTH_TIMEOUT_S
    #: The optional extras the install uses (``sftp``, ``chronos``, ...). A
    #: plain ``uv sync`` removes the ones it is not told about.
    extras: list[str] = field(default_factory=list)


@dataclass
class UpgradeReport:
    outcome: Outcome = "refused"
    previous: str | None = None
    target: str | None = None
    backup_id: str | None = None
    steps: list[str] = field(default_factory=list)
    problem: str | None = None

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.outcome]


class StepFailed(Exception):
    pass


class Upgrade:
    def __init__(
        self,
        config: UpgradeConfig,
        run: Runner,
        healthy: Callable[[], bool],
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        say: Callable[[str], None] = print,
    ) -> None:
        self.config = config
        self._run = run
        self._healthy = healthy
        self._clock = clock
        self._sleep = sleep
        self._say = say
        self.report = UpgradeReport(target=config.target)

    # ---- one step ------------------------------------------------------------------

    def _step(self, what: str, cmd: Sequence[str]) -> str:
        self._say(f"- {what}")
        self.report.steps.append(what)
        result = self._run(cmd)
        if result.code != 0:
            tail = result.output.strip().splitlines()[-3:]
            detail = f": {' '.join(tail)}" if tail else ""
            raise StepFailed(f"{what} failed (exit {result.code}){detail}")
        return result.output

    def _stonks(self, *args: str) -> list[str]:
        return ["uv", "run", "stonks", *args]

    def _sync(self) -> list[str]:
        cmd = ["uv", "sync", "--frozen"]
        for extra in self.config.extras:
            cmd += ["--extra", extra]
        return cmd

    def _dest(self) -> list[str]:
        return ["--dest", str(self.config.backup_dir)] if self.config.backup_dir else []

    def _wait_healthy(self) -> bool:
        deadline = self._clock() + self.config.health_timeout_s
        while True:
            if self._healthy():
                return True
            if self._clock() >= deadline:
                return False
            self._sleep(HEALTH_POLL_S)

    # ---- the upgrade ---------------------------------------------------------------

    def run(self) -> UpgradeReport:
        cfg, report = self.config, self.report
        try:
            self._preflight()
            self._step(
                "drain the app (the backfill parks)",
                self._stonks(
                    "ops", "drain", "--reason", f"upgrade to {cfg.target}", "--server", cfg.server
                ),
            )
            self._step("stop the app", cfg.stop)
        except StepFailed as exc:
            report.outcome, report.problem = "refused", str(exc)
            self._say(f"stopped before anything changed: {exc}")
            return report
        try:
            output = self._step(
                "take a verified backup",
                self._stonks("backup", "backup", "--no-prune", *self._dest()),
            )
            report.backup_id = _backup_id(output)
            if report.backup_id is None:
                raise StepFailed("the backup did not say which backup it wrote")
        except StepFailed as exc:
            report.outcome, report.problem = "refused", str(exc)
            self._say(f"stopped before anything changed: {exc}")
            self._start_again()
            return report
        try:
            self._step(
                f"check out {cfg.target}",
                ["git", "-c", "advice.detachedHead=false", "checkout", "--quiet", cfg.target],
            )
            self._step("install its packages", self._sync())
            self._step("apply its migrations", self._stonks("db", "init"))
            self._step("start the app", cfg.start)
            self._say(f"- wait up to {cfg.health_timeout_s:.0f} s for health")
            if not self._wait_healthy():
                raise StepFailed(f"no healthy answer within {cfg.health_timeout_s:.0f} s")
        except StepFailed as exc:
            report.problem = str(exc)
            self._say(f"upgrade failed: {exc}. Going back to {report.previous}.")
            report.outcome = "rolled_back" if self._roll_back() else "rollback_failed"
            return report
        report.outcome = "upgraded"
        self._say(
            f"upgraded {report.previous} -> {cfg.target}. Keep backup {report.backup_id} "
            "until the new version has run through one full trading day with clean health runs."
        )
        return report

    def _preflight(self) -> None:
        cfg = self.config
        if cfg.fetch:
            self._step("fetch tags", ["git", "fetch", "--tags", "--quiet", "origin"])
        dirty = self._step(
            "check the checkout has no changes", ["git", "status", "--porcelain", "-uno"]
        )
        if dirty.strip():
            raise StepFailed("the checkout has changes; commit or set them aside first")
        self._step(
            f"find {cfg.target}",
            ["git", "rev-parse", "--verify", "--quiet", f"{cfg.target}^{{commit}}"],
        )
        self.report.previous = self._current_ref()

    def _current_ref(self) -> str:
        tag = self._run(["git", "describe", "--tags", "--exact-match", "HEAD"])
        if tag.code == 0 and tag.output.strip():
            return tag.output.strip()
        sha = self._step("read the current version", ["git", "rev-parse", "HEAD"])
        return sha.strip()

    def _start_again(self) -> None:
        try:
            self._step("start the app again", self.config.start)
        except StepFailed as exc:
            self._say(f"could not start the app again: {exc}")

    def _roll_back(self) -> bool:
        report = self.report
        assert report.previous is not None and report.backup_id is not None
        self._run(self.config.stop)  # it may have stopped already
        report.steps.append("stop the app")
        try:
            self._step(
                f"check out {report.previous}",
                ["git", "-c", "advice.detachedHead=false", "checkout", "--quiet", report.previous],
            )
            self._step("install its packages", self._sync())
            self._step(
                f"restore backup {report.backup_id} (the data it replaces is moved aside)",
                self._stonks(
                    "backup",
                    "restore",
                    report.backup_id,
                    "--force",
                    "--reason",
                    f"upgrade to {report.target} failed",
                    *self._dest(),
                ),
            )
            self._step("start the app", self.config.start)
        except StepFailed as exc:
            report.problem = f"{report.problem}; the rollback failed too: {exc}"
            self._say(f"the rollback failed: {exc}. Restore by hand: docs/operations.md.")
            return False
        if not self._wait_healthy():
            report.problem = f"{report.problem}; {report.previous} did not answer health either"
            self._say(f"{report.previous} did not answer health either.")
            return False
        self._say(f"back on {report.previous} with the data from backup {report.backup_id}.")
        return True


def _backup_id(output: str) -> str | None:
    """The id in ``backup <id> written to ...``."""
    for line in output.splitlines():
        words = line.split()
        if len(words) >= 3 and words[0] == "backup" and words[2] == "written":
            return words[1]
    return None


# ---- the real world -----------------------------------------------------------------


def run_hidden(cmd: Sequence[str]) -> Result:  # pragma: no cover - runs real commands
    flags = _NO_WINDOW if os.name == "nt" else 0
    try:
        done = subprocess.run(
            list(cmd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
            check=False,
        )
    except OSError as exc:
        return Result(127, str(exc))
    return Result(done.returncode, (done.stdout or "") + (done.stderr or ""))


def http_healthy(server: str) -> Callable[[], bool]:  # pragma: no cover - needs a server
    url = server.rstrip("/") + "/api/health"

    def check() -> bool:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                return response.status == 200
        except (urllib.error.URLError, OSError):
            return False

    return check


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--to", required=True, help="the tag (or commit) to upgrade to")
    parser.add_argument("--server", default=DEFAULT_SERVER, help="the running app's URL")
    parser.add_argument(
        "--stop", default=None, help="the command that stops the app (default Stop-Service)"
    )
    parser.add_argument(
        "--start", default=None, help="the command that starts the app (default Start-Service)"
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=None,
        help="where the upgrade's backup goes (default <backup dir>/upgrades)",
    )
    parser.add_argument(
        "--extra",
        action="append",
        default=[],
        dest="extras",
        help="an optional extra this install uses, such as sftp (repeat for more). "
        "uv sync removes the extras it is not told about",
    )
    parser.add_argument("--no-fetch", action="store_true", help="do not fetch tags first")
    args = parser.parse_args(argv)
    backup_dir = args.backup_dir or default_upgrades_dir(run_hidden)
    config = UpgradeConfig(
        target=args.to,
        server=args.server,
        stop=_command(args.stop) or list(DEFAULT_STOP),
        start=_command(args.start) or list(DEFAULT_START),
        backup_dir=backup_dir,
        fetch=not args.no_fetch,
        extras=args.extras,
    )
    report = Upgrade(config, run_hidden, http_healthy(args.server)).run()
    return report.exit_code


def _command(text: str | None) -> list[str] | None:
    if not text:
        return None
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", text]


#: Prints the configured backup folder. It runs in a child process: importing
#: ``stonks`` here would load compiled packages into this one, and Windows
#: then refuses to replace them during ``uv sync``.
_BACKUP_ROOT = (
    "from stonks.config import load_settings;"
    "from stonks.ops.backup import configured_target;"
    "print('backup-root=' + str(configured_target(load_settings(None)).root))"
)


def default_upgrades_dir(run: Runner) -> Path | None:
    """``<backup dir>/upgrades`` as the install's own settings place it, or
    None when they cannot be read."""
    result = run(["uv", "run", "python", "-c", _BACKUP_ROOT])
    if result.code != 0:
        return None
    for line in reversed(result.output.splitlines()):
        if line.startswith("backup-root="):
            root = line.removeprefix("backup-root=").strip()
            return Path(root) / UPGRADES_FOLDER if root else None
    return None


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
