"""Migration names next to their numbers (REQ-OPS-CD-20, review finding 5).

Both stores used to record only the leading number of a migration file. A
branch that applied its own ``068_x`` to a database made ``main``'s
different ``068_y`` look applied, so it was skipped for ever. Each store now
records the file's stem too and refuses to start when a number it applied
belongs to a different file in this release. Rows from before names were
stored are filled in with this release's stem the first time it runs.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

__all__ = ["MigrationMismatch", "check_names", "files_by_number"]


class MigrationMismatch(RuntimeError):
    """The database applied a migration under this number from another file."""


def files_by_number(paths: Iterable[Path]) -> dict[int, str]:
    out: dict[int, str] = {}
    for path in paths:
        out[int(path.stem.split("_", 1)[0])] = path.stem
    return out


def check_names(
    store: str, applied: Mapping[int, str | None], files: Mapping[int, str]
) -> list[tuple[int, str]]:
    """The ``(version, stem)`` rows whose name is still empty, to fill in.
    Raises :class:`MigrationMismatch` when an applied number carries another
    file's name than this release's file of that number."""
    fill: list[tuple[int, str]] = []
    wrong: list[str] = []
    for version, name in sorted(applied.items()):
        stem = files.get(version)
        if stem is None:
            continue  # applied by a newer release; nothing to compare
        if not name:
            fill.append((version, stem))
        elif name != stem:
            wrong.append(f"{version:03d} is {name} in the database but {stem} in this release")
    if wrong:
        raise MigrationMismatch(
            f"the {store} database was migrated by other code: "
            + "; ".join(wrong)
            + ". Restore a backup taken before it, or run the release that wrote it."
        )
    return fill
