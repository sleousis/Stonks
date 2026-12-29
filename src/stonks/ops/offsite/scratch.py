"""The work folder of off-machine backups (REQ-OPS-BAK-21).

A push seals a whole copy of the backup before it goes up, and a restore
drill unpacks and restores one. Both need as much room as the backup, so
they work beside the backups (or in ``[backup.offsite] work_dir``), never in
the system temp folder. The disk is asked first, and what a cut-off run left
behind is removed first.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

from stonks.logging import get_logger
from stonks.ops import disk
from stonks.ops.backup import BackupError

__all__ = ["DRILL", "DRILL_KEPT", "SEALED", "require_room", "sweep", "tree_size", "work_folder"]

_log = get_logger("stonks.ops.offsite")

#: Folder name prefixes: a sealed copy on its way up, a restore drill, and
#: a drill whose data somebody asked to keep (never swept). Older versions
#: named every drill ``stonks-drill-``, kept ones too, so that name is left
#: alone. Short, because Windows limits a path to 260 characters and a backup
#: unpacks into deep folders.
SEALED = "stonks-offsite-"
DRILL = "stonks-dr-"
DRILL_KEPT = "stonks-kept-"

#: A folder nothing wrote to for this long belongs to a run that died.
LEFT_BEHIND_SECONDS = 24 * 3600.0


def work_folder(root: Path | None, prefix: str) -> Path:
    """A new folder of its own under ``root`` (default: the system temp
    folder), after the left-behind ones there are gone."""
    try:
        if root is not None:
            root.mkdir(parents=True, exist_ok=True)
            sweep(root)
        # Older versions sealed in the system temp folder.
        sweep(Path(tempfile.gettempdir()), prefixes=(SEALED,))
        return Path(tempfile.mkdtemp(prefix=prefix, dir=root))
    except OSError as exc:
        raise BackupError(f"the off-machine backup has no work folder: {exc}") from exc


def sweep(root: Path, prefixes: tuple[str, ...] = (SEALED, DRILL)) -> list[Path]:
    """Remove the work folders a run that died left under ``root``. What
    cannot be removed is left for the next time."""
    gone = []
    try:
        found = [p for p in root.iterdir() if p.name.startswith(prefixes)]
    except OSError:
        return []
    for path in found:
        if path.is_symlink() or not path.is_dir():
            continue
        try:
            newest = max(p.stat().st_mtime for p in (path, *path.iterdir()))
        except OSError:
            continue
        if time.time() - newest < LEFT_BEHIND_SECONDS:
            continue
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            gone.append(path)
    if gone:
        _log.info("offsite.leftovers_removed", folders=[p.name for p in gone])
    return gone


def tree_size(folder: Path) -> int:
    """Bytes a copy of ``folder`` takes, as plain files or as one archive."""
    total = 0
    for path in folder.rglob("*"):
        # An archive adds a header and padding per entry.
        total += 1536 + (path.stat().st_size if path.is_file() else 0)
    return total


def require_room(dest: Path, size: int, doing: str, *, margin_pct: float) -> None:
    """Refuse work its disk cannot hold, before a single file is written."""
    short = disk.shortage(dest, int(size * (1 + margin_pct / 100)), "the work disk")
    if short is not None:
        raise BackupError(
            f"not enough free space to {doing}: {short}. Free some space or point"
            " [backup.offsite].work_dir at a bigger disk; every backup was kept."
        )
