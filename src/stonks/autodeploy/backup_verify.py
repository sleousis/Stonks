"""The deployer's own check of an update's backup (REQ-OPS-CD-18).

A release from before 2026-12-15 verifies the backup inside one request,
and the app cuts every request at ``[api] request_budget_seconds`` (120 s).
A backup of millions of bar files takes far longer, so the update gave up.
The deployer now runs the running release's own ``stonks backup verify``,
hidden, with a limit of hours. Meanwhile ``keep_drained`` asks the app for
the backup job about once a minute, which keeps the drained app drained.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from stonks.autodeploy.app_client import BackupFailed
from stonks.autodeploy.system import Clock, Shell

#: What :meth:`AppClient.backup` calls: ``(backup_id, keep_drained)``.
Verify = Callable[[str, Callable[[], None]], None]


class DiskVerifier:
    """``stonks backup verify <id>`` from one release, waited for."""

    def __init__(
        self,
        shell: Shell,
        clock: Clock,
        *,
        stonks: Path,
        cwd: Path,
        env: dict[str, str],
        log: Path,
        timeout_s: float,
        poll_s: float = 5.0,
        renew_s: float = 60.0,
    ) -> None:
        self.shell = shell
        self.clock = clock
        self.stonks = stonks
        self.cwd = cwd
        self.env = env
        self.log = log
        self.timeout_s = timeout_s
        self.poll_s = poll_s
        self.renew_s = renew_s

    def __call__(self, backup_id: str, keep_drained: Callable[[], None]) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        start = self.log.stat().st_size if self.log.is_file() else 0
        try:
            proc = self.shell.spawn(
                [str(self.stonks), "backup", "verify", backup_id],
                cwd=self.cwd,
                env=self.env,
                log=self.log,
            )
        except OSError as exc:
            raise BackupFailed(f"the check of backup {backup_id} could not start: {exc}") from None
        waited = renewed = 0.0
        while (code := proc.poll()) is None:
            if waited >= self.timeout_s:
                proc.terminate()
                raise BackupFailed(
                    f"the check of backup {backup_id} did not finish within {int(self.timeout_s)} s"
                )
            self.clock.sleep(self.poll_s)
            waited += self.poll_s
            if waited - renewed >= self.renew_s:
                renewed = waited
                keep_drained()
        if code != 0:
            said = _tail(self.log, start) or f"exit code {code}"
            raise BackupFailed(f"backup {backup_id} failed verification: {said}")


def _tail(log: Path, start: int, limit: int = 300) -> str:
    """What this run wrote to ``log``, last ``limit`` characters, one line."""
    try:
        with log.open("rb") as handle:
            handle.seek(start)
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    return " ".join(text.split())[-limit:]
