"""The deployer checks an update's backup on disk itself (REQ-OPS-CD-18).

On 2026-12-15 the running app verified a backup of 4.3 million bar files
inside one request and was cut at 120 s, so the update gave up. The check
now runs as the current release's own ``stonks backup verify``, hidden,
with a limit of hours, while the app is kept drained.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stonks.autodeploy.app_client import BackupFailed
from stonks.autodeploy.backup_verify import DiskVerifier

from .fakes import FakeClock, FakeProc, FakeShell


class _Finishing(FakeProc):
    """Exits with ``code`` once the clock passed ``after`` seconds."""

    def __init__(self, clock: FakeClock, after: float, code: int) -> None:
        super().__init__(None)
        self.clock, self.after, self.final = clock, after, code

    def poll(self) -> int | None:
        if self.code is None and self.clock.slept >= self.after:
            self.code = self.final
        return self.code


def _verifier(tmp_path: Path, shell: FakeShell, clock: FakeClock, timeout_s: float = 6 * 3600):
    return DiskVerifier(
        shell,
        clock,
        stonks=tmp_path / "rel" / "stonks.exe",
        cwd=tmp_path / "rel",
        env={"STONKS_DATA_DIR": "D:/data"},
        log=tmp_path / "logs" / "verify.log",
        timeout_s=timeout_s,
    )


def test_a_long_check_runs_hidden_and_keeps_the_app_drained(tmp_path: Path) -> None:
    clock, shell = FakeClock(), FakeShell()
    shell.proc_factory = lambda: _Finishing(clock, after=90 * 60, code=0)
    kept: list[float] = []
    _verifier(tmp_path, shell, clock)("b1", lambda: kept.append(clock.slept))
    [spawned] = shell.spawned
    assert spawned["args"] == [str(tmp_path / "rel" / "stonks.exe"), "backup", "verify", "b1"]
    assert spawned["cwd"] == tmp_path / "rel"
    assert spawned["env"]["STONKS_DATA_DIR"] == "D:/data"
    assert clock.slept >= 90 * 60
    # Once a minute the drain is renewed (it expires after 15 min unasked).
    assert len(kept) == 90 and kept[0] == 60


def test_a_failed_check_names_what_the_command_said(tmp_path: Path) -> None:
    clock, shell = FakeClock(), FakeShell()
    log = tmp_path / "logs" / "verify.log"

    def failing() -> FakeProc:
        log.write_text("old run\nbackup b1 FAILED verification:\nchecksum bars/x\n", "utf-8")
        return FakeProc(1)

    shell.proc_factory = failing
    with pytest.raises(BackupFailed, match=r"backup b1 failed verification:.*checksum bars/x"):
        _verifier(tmp_path, shell, clock)("b1", lambda: None)


def test_a_check_past_its_limit_is_stopped_and_fails(tmp_path: Path) -> None:
    clock, shell = FakeClock(), FakeShell()
    procs: list[FakeProc] = []

    def endless() -> FakeProc:
        procs.append(FakeProc(None))
        return procs[-1]

    shell.proc_factory = endless
    with pytest.raises(BackupFailed, match="did not finish within 600 s"):
        _verifier(tmp_path, shell, clock, timeout_s=600)("b1", lambda: None)
    assert procs[0].terminated and clock.slept == 600


def test_a_check_that_cannot_start_fails_the_backup(tmp_path: Path) -> None:
    clock, shell = FakeClock(), FakeShell()

    def missing() -> FakeProc:
        raise FileNotFoundError("stonks.exe")

    shell.proc_factory = missing
    with pytest.raises(BackupFailed, match="could not start"):
        _verifier(tmp_path, shell, clock)("b1", lambda: None)
