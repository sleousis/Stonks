"""The marker of a restore that has not finished (REQ-OPS-BAK-7).

A restore moves the live data aside and copies the backup in, which takes
hours on a full bar store. A power cut or a killed process in between leaves
a folder that is neither the old data nor the new one, and no handler gets to
put it right. So the restore writes ``restore-in-progress.json`` beside the
state DB before it moves anything, naming every path it moves, and removes it
as its last step. While the file is there ``stonks serve`` and ``stonks db
init`` refuse the folder, and :func:`stonks.ops.restore.undo_restore` or the
next restore with ``--force`` puts the old data back from it.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from stonks.ops.backup import DataPaths

MARKER_FILE = "restore-in-progress.json"


@dataclass(frozen=True)
class UnfinishedRestore:
    marker: Path
    backup_id: str = "unknown"
    #: Each path the restore moves aside and its name there. A pair whose
    #: second path does not exist was not moved.
    moved: list[tuple[Path, Path]] = field(default_factory=list)
    #: Where it restored to. ``None`` when the file cannot be read: then
    #: nothing can be put back from it, and a person has to look.
    target: DataPaths | None = None

    def sentence(self) -> str:
        where = self.marker.parent
        if self.target is None:
            return (
                f"a restore into {where} did not finish and its marker {self.marker} cannot be "
                "read, so Stonks cannot tell which files are the old data (they end in "
                ".pre-restore-<time>). See docs/runbooks/restore.md"
            )
        return (
            f"a restore of {self.backup_id} into {where} did not finish, so the data there is "
            "not whole. Put the old data back with: stonks backup undo-restore. Or restore "
            "again with --force"
        )


def marker_path(state_path: str | Path) -> Path:
    return Path(state_path).parent / MARKER_FILE


def unfinished_restore(state_path: str | Path) -> UnfinishedRestore | None:
    """The restore that did not finish in the folder of ``state_path``."""
    marker = marker_path(state_path)
    if not marker.exists():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        # A path in the marker's folder is written relative to it, so the
        # folder may have moved, or be mounted elsewhere in a container.
        at = marker.parent
        moved = [(at / original, at / aside) for original, aside in data["moved"]]
        paths = data["target"]
        target = DataPaths(at / paths["lake"], at / paths["state"], at / paths["artifacts"])
        return UnfinishedRestore(marker, str(data["backup_id"]), moved, target)
    except (OSError, ValueError, KeyError, TypeError):
        return UnfinishedRestore(marker)


def begin(
    target: DataPaths, backup_id: str, moved: list[tuple[Path, Path]], started_at: datetime
) -> None:
    """Write the marker, on the disk before this returns."""
    marker = marker_path(target.state)
    marker.parent.mkdir(parents=True, exist_ok=True)

    def text_of(path: Path) -> str:
        if path.parent == marker.parent:
            return path.name
        return str(path.absolute())

    text = json.dumps(
        {
            "backup_id": backup_id,
            "started_at": started_at.isoformat(),
            "target": {
                "lake": text_of(target.lake),
                "state": text_of(target.state),
                "artifacts": text_of(target.artifacts),
            },
            "moved": [[text_of(original), text_of(aside)] for original, aside in moved],
        },
        indent=2,
    )
    tmp = marker.with_name(f"{MARKER_FILE}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, marker)
    except OSError:
        with contextlib.suppress(OSError):  # the first error says more
            tmp.unlink(missing_ok=True)
        raise


def finish(state_path: str | Path) -> None:
    marker_path(state_path).unlink(missing_ok=True)
