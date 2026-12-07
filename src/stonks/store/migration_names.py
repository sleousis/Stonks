"""Migration names next to their numbers (REQ-OPS-CD-20, review finding 5).

Both stores used to record only the leading number of a migration file. A
branch that applied its own ``068_x`` to a database made ``main``'s
different ``068_y`` look applied, so it was skipped for ever. Each store now
records the file's stem too and refuses to start when a number it applied
belongs to a different file in this release. Rows from before names were
stored are filled in with this release's stem the first time it runs.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

__all__ = ["MOVED", "MigrationMismatch", "check_names", "files_by_number", "renumber_legacy"]

#: State migrations main renumbered after a database may have applied them
#: under another number: stem -> (earlier numbers, a query that returns a row
#: when the file's change is in the database). Main once had two ``072``
#: files (PR #116 and #121); PR #144 moved the chat ones to 073 and 074. A
#: database migrated in between ran ``072_assistant_chat`` as 072 and never
#: ran the gateway file, and its rows carry no names to tell.
MOVED: dict[str, tuple[tuple[int, ...], str]] = {
    "072_gateway_readonly_stage": (
        (),
        "SELECT 1 FROM sqlite_master WHERE type = 'trigger' AND name = 'orders_never_deleted'",
    ),
    "073_assistant_chat": (
        (72,),
        "SELECT 1 FROM pragma_table_info('assistant_conversations') WHERE name = 'active_leaf_id'",
    ),
    "074_assistant_queue_edit_hold": (
        (73,),
        "SELECT 1 FROM pragma_table_info('assistant_queue') WHERE name = 'editing_until'",
    ),
}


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


def renumber_legacy(
    applied: Mapping[int, str | None],
    files: Mapping[int, str],
    present: Callable[[str], bool],
    moved: Mapping[str, tuple[tuple[int, ...], str]] = MOVED,
) -> tuple[list[int], list[tuple[int, str]]]:
    """Rows from before names were kept that may stand for a renumbered
    file (:data:`MOVED`): ``(versions to delete, (version, stem) to insert)``.

    Only unnamed rows under a number a moved file has or had are touched.
    Each moved file whose schema probe (``present(query)``) finds its change
    is recorded under its number in this release; one that is absent is
    left to run. An unnamed row no moved file claims is kept as it is.
    """
    legacy = {v for v, name in applied.items() if not name}
    stems = {stem: number for number, stem in files.items()}
    touched: set[int] = set()
    found: dict[str, bool] = {}
    for stem, (earlier, query) in moved.items():
        number = stems.get(stem)
        if number is None:
            continue
        numbers = {number, *earlier} & legacy
        if not numbers:
            continue
        touched |= numbers
        found[stem] = present(query)
    if not touched:
        return [], []
    claim = sorted((stems[stem], stem) for stem, here in found.items() if here)
    claimed = {number for number, _ in claim}
    named = {v for v, name in applied.items() if name}
    if claimed & named:
        raise MigrationMismatch(
            "the state database holds a named migration where a renumbered one belongs: "
            + ", ".join(f"{v:03d}" for v in sorted(claimed & named))
        )
    # A row goes when its number is re-recorded, or when this release's file
    # of that number is a moved one whose change is absent (the row stood
    # for another file). A row only an unmoved file explains stays.
    drop = sorted(
        v for v in touched if v in claimed or (files.get(v) in found and not found[files[v]])
    )
    return drop, claim
