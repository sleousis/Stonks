"""Whether the disks that hold Stonks' data are encrypted (REQ-QUAL-THR-3).

The databases, the local backups and the key file sit on these disks, so
their encryption is what keeps them closed when the machine is not in its
owner's hands. Stonks cannot turn it on. It reads the state and the health
report tells the admins (``disk_encryption``).

:data:`DiskReader` is the seam over the operating system. Windows answers
through the same shell property that Explorer shows, which needs no admin
rights. Linux answers yes for a dm-crypt (LUKS) disk. Every other disk, a
container's included, answers ``None``: this machine cannot tell.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.logging import get_logger

_log = get_logger("stonks.ops.disk_encryption")

#: Whether the disk that holds a path is encrypted. ``None``: cannot tell.
DiskReader = Callable[[Path], bool | None]

#: How long a result is shown before it is read again.
REFRESH_AFTER = timedelta(hours=6)
READ_TIMEOUT_SECONDS = 20.0

_DRIVE = re.compile(r"^[A-Za-z]:$")
#: ``System.Volume.BitLockerProtection``: 1 is on. 3 is still encrypting and
#: 5 is suspended (the key lies open on the disk), so neither counts as on.
_ON = {"1"}
_NOT_ON = {"2", "3", "4", "5"}


def windows_disk(path: Path) -> bool | None:
    drive = path.resolve().drive
    if not _DRIVE.match(drive):
        return None  # a network share: not this machine's disk
    shell = (
        Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        / "System32"
        / "WindowsPowerShell"
        / "v1.0"
        / "powershell.exe"
    )
    script = (
        f"(New-Object -ComObject Shell.Application).NameSpace('{drive}')"
        ".Self.ExtendedProperty('System.Volume.BitLockerProtection')"
    )
    done = subprocess.run(
        [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=READ_TIMEOUT_SECONDS,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    said = done.stdout.strip()
    return True if said in _ON else False if said in _NOT_ON else None


def linux_disk(path: Path, sys_block: Path = Path("/sys/dev/block")) -> bool | None:
    """``True`` when the disk, or one under it (LVM on LUKS), is dm-crypt.
    Never ``False``: a guest does not see how its host stores the disk."""
    device = os.stat(path).st_dev
    todo = [sys_block / f"{os.major(device)}:{os.minor(device)}"]
    for block in todo:  # grows while it is read
        uuid = block / "dm" / "uuid"
        if uuid.is_file() and uuid.read_text(encoding="utf-8").startswith("CRYPT-"):
            return True
        slaves = block / "slaves"
        if slaves.is_dir():
            todo += sorted(slaves.iterdir())
    return None


def read_disk(path: Path) -> bool | None:
    return windows_disk(path) if os.name == "nt" else linux_disk(path)


def disks_encrypted(paths: Iterable[Path], read: DiskReader) -> bool | None:
    """``False`` when one disk is known to be open, ``None`` when one cannot
    be read, ``True`` only when every disk said yes."""
    found = [read(p) for p in paths]
    if False in found:
        return False
    return True if found and None not in found else None


class DiskEncryptionWatch:
    """The last answer. :meth:`latest` returns at once and reads the disks
    again in the background when the answer is old."""

    def __init__(self, *, read: DiskReader | None = None, clock: Clock = SYSTEM_CLOCK) -> None:
        self._read_disk = read
        self._clock = clock
        self._lock = threading.Lock()
        self._answer: bool | None = None
        self._key: tuple[Path, ...] | None = None
        self._read_at: datetime | None = None
        self._thread: threading.Thread | None = None

    def latest(self, paths: Iterable[Path]) -> bool | None:
        """``None`` while the first read runs, or when nobody can tell."""
        key = tuple(sorted({_disk_of(p) for p in paths}))
        with self._lock:
            if self._key != key:
                self._key, self._answer, self._read_at = key, None, None
            old = self._read_at is None or self._clock.now() - self._read_at >= REFRESH_AFTER
            if old and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(
                    target=self._read, args=(key,), name="stonks-disk-encryption", daemon=True
                )
                self._thread.start()
            return self._answer

    def wait(self, timeout: float) -> None:
        """Wait for a read in progress (tests)."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _read(self, key: tuple[Path, ...]) -> None:
        answer: bool | None = None
        try:
            answer = disks_encrypted(key, self._read_disk or read_disk)
        except Exception as exc:  # a health line never breaks on the shell
            _log.warning("disk_encryption.read_failed", error_type=type(exc).__name__)
        with self._lock:
            if self._key == key:
                self._answer, self._read_at = answer, self._clock.now()


def _disk_of(path: Path) -> Path:
    """The drive on Windows, so files on one disk are read once."""
    anchor = Path(path).absolute()
    return Path(anchor.anchor) if os.name == "nt" else anchor.parent


#: The process's one watch, read by the health report.
DISK_ENCRYPTION_WATCH = DiskEncryptionWatch()
