"""The rehearsal before any downtime (REQ-OPS-CD-17).

The new release must import, apply its pending migrations to a scratch copy
of the latest state backup, and answer ``/api/health`` on a scratch port
with a scratch data folder within 60 s. It runs with no secret from the env
file and with ``STONKS_REHEARSAL=1``, so it cannot reach a broker, a bot or
a data vendor, and it never touches the live data folder: the state copy is
read from a finished backup.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from stonks.autodeploy.contract import REHEARSAL_ENV, RELEASE_SHA_ENV
from stonks.autodeploy.files import UnsafeDelete, remove_tree
from stonks.autodeploy.http import Http, HttpUnavailable
from stonks.autodeploy.system import Clock, Shell

SCRATCH_DIR = "scratch"


def free_port(preferred: int) -> int:
    """``preferred`` when nothing listens there, else a port the OS picks
    (review finding 14: never answer for another process)."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def venv_exe(release: Path, name: str) -> Path:
    """``<release>/.venv/Scripts/<name>.exe`` on Windows, ``bin/<name>`` elsewhere."""
    if sys.platform == "win32":
        return release / ".venv" / "Scripts" / f"{name}.exe"
    return release / ".venv" / "bin" / name


def latest_state_backup(backups: Path) -> Path | None:
    """The state DB of the newest finished backup (one with a manifest)."""
    if not backups.is_dir():
        return None
    found: list[tuple[float, Path]] = []
    for folder in backups.iterdir():
        state = folder / "state" / "state.sqlite"
        if (folder / "manifest.json").is_file() and state.is_file():
            found.append((state.stat().st_mtime, state))
    return max(found)[1] if found else None


@dataclass
class RehearsalResult:
    ok: bool
    reason: str | None = None
    used_backup: bool = False


class Rehearsal:
    def __init__(
        self,
        *,
        shell: Shell,
        clock: Clock,
        http: Http,
        home: Path,
        backups: Path,
        port: int = 8011,
        timeout_seconds: int = 60,
    ) -> None:
        self.shell = shell
        self.clock = clock
        self.http = http
        self.root = home / SCRATCH_DIR
        self.backups = backups
        self.port = port
        self.timeout = timeout_seconds

    def run(self, release: Path, sha: str) -> RehearsalResult:
        scratch = self.root / sha[:12]
        try:
            return self._run(release, scratch, sha)
        finally:
            if scratch.exists():
                with contextlib.suppress(OSError, UnsafeDelete):
                    remove_tree(scratch, self.root)

    def _run(self, release: Path, scratch: Path, sha: str = "") -> RehearsalResult:
        self._sha = sha
        python = venv_exe(release, "python")
        stonks = venv_exe(release, "stonks")
        imported = self.shell.run(
            [str(python), "-c", "import stonks.api.server, stonks.cli"],
            cwd=release,
            env=self._env(scratch),
            timeout=180,
        )
        if not imported.ok:
            return RehearsalResult(False, f"the release does not import: {_tail(imported.stderr)}")
        if scratch.exists():
            remove_tree(scratch, self.root)
        scratch.mkdir(parents=True)
        backup = latest_state_backup(self.backups)
        if backup is not None:
            shutil.copy2(backup, scratch / "state.sqlite")
        init = self.shell.run(
            [str(stonks), "db", "init"], cwd=release, env=self._env(scratch), timeout=600
        )
        if not init.ok:
            return RehearsalResult(
                False, f"migrations failed on a copy of the state: {_tail(init.stderr)}"
            )
        port = free_port(self.port)
        proc = self.shell.spawn(
            [str(stonks), "serve", "--host", "127.0.0.1", "--port", str(port)],
            cwd=release,
            env=self._env(scratch),
            log=scratch / "serve.log",
        )
        try:
            waited = 0.0
            while waited < self.timeout:
                if proc.poll() is not None:
                    return RehearsalResult(
                        False, "the release exited during the rehearsal", backup is not None
                    )
                try:
                    resp = self.http.request(
                        "GET", f"http://127.0.0.1:{port}/api/health", timeout=5
                    )
                    if resp.status == 200:
                        answered = _rehearsal_sha(resp)
                        if sha and answered is not None and answered != sha:
                            return RehearsalResult(
                                False,
                                f"another process answered on port {port} ({answered[:7]})",
                                backup is not None,
                            )
                        return RehearsalResult(True, None, backup is not None)
                except HttpUnavailable:
                    pass
                self.clock.sleep(2)
                waited += 2
            return RehearsalResult(
                False,
                f"the release did not answer /api/health within {self.timeout} s",
                backup is not None,
            )
        finally:
            # A scratch process on scratch data: stopping it loses nothing.
            proc.terminate()
            proc.wait(30)

    def _env(self, scratch: Path) -> dict[str, str]:
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("STONKS_", "EODHD", "ALPACA", "VIRTUAL_ENV", "UV_PROJECT"))
        }
        env.update(
            {
                "STONKS_DATA_DIR": str(scratch),
                REHEARSAL_ENV: "1",
                RELEASE_SHA_ENV: getattr(self, "_sha", "") or "",
                "STONKS_BACKFILL_IN_APP": "false",
                "STONKS_BACKFILL_AUTO_START": "false",
                "PYTHONIOENCODING": "utf-8",
            }
        )
        return env


def _rehearsal_sha(resp: object) -> str | None:
    """The sha a rehearsal serve reports in its health answer."""
    import json

    body = getattr(resp, "body", None) or getattr(resp, "text", None)
    data = getattr(resp, "json", None)
    try:
        if callable(data):
            data = data()
        elif data is None and body:
            data = json.loads(body if isinstance(body, str) else body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if isinstance(data, dict):
        value = data.get("rehearsal_sha")
        return str(value) if value else None
    return None


def _tail(text: str, size: int = 300) -> str:
    text = text.strip()
    return text[-size:] if len(text) > size else text
