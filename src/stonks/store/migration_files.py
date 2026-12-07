"""List a migrations folder as ``(number, path)`` pairs, one file per number.

Both runners (``SqliteState.migrate`` and ``DuckDBLake.migrate``) record a
migration by its number only. Two files with one number would make the
second one fail on the ``schema_migrations`` primary key on a fresh DB, and
be skipped for good on a DB that already recorded the number. So a
duplicate is refused here, before anything is applied."""

from __future__ import annotations

from pathlib import Path


class DuplicateMigrationError(RuntimeError):
    """Two migration files in one folder share a number."""


def migration_number(path: Path) -> int:
    return int(path.stem.split("_", 1)[0])


def migration_files(folder: Path) -> list[tuple[int, Path]]:
    """Every ``*.sql`` file in ``folder`` with its number, in number order.

    Raises ``DuplicateMigrationError`` naming the files when two share a
    number."""
    by_number: dict[int, list[Path]] = {}
    for path in sorted(folder.glob("*.sql")):
        by_number.setdefault(migration_number(path), []).append(path)
    clashes = {n: ps for n, ps in by_number.items() if len(ps) > 1}
    if clashes:
        detail = "; ".join(
            f"{n:03d}: {', '.join(p.name for p in ps)}" for n, ps in sorted(clashes.items())
        )
        raise DuplicateMigrationError(
            f"Migrations in {folder} share a number ({detail}). "
            "Give each file its own number before migrating."
        )
    return [(n, ps[0]) for n, ps in sorted(by_number.items())]
