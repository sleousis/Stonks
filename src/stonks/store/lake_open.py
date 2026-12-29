"""Why a lake file does not open, in plain words (REQ-DATA-STORE-14).

``stonks serve`` starts without its lake, and the health report names the
file and the reason. This turns DuckDB's message into that sentence. The
folder never appears in it: people who are not admins read the report.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from stonks.store.lake import DuckDBLake, LakeLocked, is_lock_conflict

#: What opening a lake raises when the file, not the code, is the problem.
#: DuckDB raises its base error for a corrupt file.
OPEN_ERRORS: tuple[type[Exception], ...] = (LakeLocked, duckdb.Error, OSError)

_RESTORE = "See docs/runbooks/restore.md"


def is_file_problem(exc: BaseException) -> bool:
    """True when an error on a lake that did open still means its file is
    damaged or cannot be read, so migrating it cannot work either. A
    migration that is wrong, or refuses to drop data, is not one."""
    if isinstance(exc, duckdb.IOException | duckdb.FatalException | duckdb.SerializationException):
        return True
    return isinstance(exc, duckdb.Error) and "corrupt" in str(exc).lower()


def open_problem(path: str | Path, exc: BaseException) -> str:
    """One sentence on why the lake at ``path`` did not open, from what
    opening it raised."""
    path = Path(path)
    text = " ".join(str(exc).split())
    low = text.lower()
    if "invalidated" in low:
        # DuckDB gave the open database up after an error it could not undo
        why = (
            "a storage error stopped it, often a full disk. Check the free space. "
            "The app opens it again by itself once nothing uses it any more"
        )
    elif isinstance(exc, LakeLocked) or is_lock_conflict(exc) or "being used by another" in low:
        why = "another process has it open. Close that process and the app picks the file up"
    elif "newer version" in low or "version number" in low:
        why = (
            "a newer DuckDB wrote it than this install can read. Update Stonks, "
            "or restore a backup this version wrote"
        )
    elif "not a valid duckdb" in low or "corrupt" in low or "could not read all bytes" in low:
        why = f"the file is damaged or not a lake. {_RESTORE}"
    else:
        for shown in (str(path), path.as_posix(), str(path.parent), path.parent.as_posix()):
            text = text.replace(shown, path.name if shown.endswith(path.name) else "")
        why = text[:300] or type(exc).__name__
    return f"the lake file {path.name} cannot be opened: {why}"


def open_or_problem(path: str | Path) -> tuple[DuckDBLake | None, str | None]:
    """The open lake, or ``None`` and why not, for the health checks of the
    shell and the local scheduler. A lake another process holds still
    raises ``LakeLocked``: that is the running app, not a bad file."""
    try:
        return DuckDBLake(path), None
    except LakeLocked:
        raise
    except OPEN_ERRORS as exc:
        if is_lock_conflict(exc):
            raise
        return None, open_problem(path, exc)
