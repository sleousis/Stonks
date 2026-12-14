"""Say in the changelog which upgrades cannot be undone (REQ-OPS-CI-14).

Stonks has no down migrations. Most migrations only add, so the previous
release still runs on the migrated stores. A **one-way** migration changes or
removes stored values, or leaves the data in a shape the previous release does
not write, so the only way back is the backup taken before the upgrade. Its
file says so in a comment::

    -- one-way: every token without an end date gets one.

A migration that drops or rewrites something and still keeps every value says
``-- two-way: <why>`` instead.

The section of CHANGELOG.md that ships the migrations then carries a
``### One-way upgrade`` heading that names each one by its number, such as
"state migration 078". The release notes are that section, so they carry the
mark too. A release that moves to another major version of DuckDB writes lake
files the older one cannot open, and names "DuckDB <major>" there.

What is new since the last release comes from ``tests/fixtures/releases``: each
release leaves its migration numbers and DuckDB version there
(``tools/release_snapshot.py``).

- ``python -m tools.one_way_check`` checks ``[Unreleased]``. A migration that
  looks destructive and says neither is a warning.
- ``--release 1.2.0`` checks that section, and such a migration is an error.
  The release workflow runs this before it builds anything.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

HEADING = "### One-way upgrade"
STORES = {"state": "migrations_sqlite", "lake": "migrations_duckdb"}
MARK = re.compile(r"^--\s*(one|two)-way:[ \t]*(\S.*)$", re.MULTILINE)

_COMMENT = re.compile(r"--[^\n]*")
_TRIGGER = re.compile(
    r"CREATE\s+(?:TEMP\s+)?TRIGGER\b.*?\bBEGIN\b.*?\bEND\s*;", re.IGNORECASE | re.DOTALL
)
_CREATED = re.compile(
    r"^CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?\"?(\w+)", re.IGNORECASE
)
_DROPPED = re.compile(r"^DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?\"?(\w+)", re.IGNORECASE)
_REWRITES = re.compile(
    r"^(?:UPDATE|DELETE\s+FROM)\s+(?!sqlite_sequence\b)"
    r"|^ALTER\s+TABLE\b.*\b(?:DROP\s+COLUMN|RENAME|(?:SET\s+DATA\s+)?TYPE)\b",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class Migration:
    store: str
    number: int
    path: Path

    @property
    def label(self) -> str:
        return f"{self.store} migration {self.number:03d}"


@dataclass(frozen=True)
class Baseline:
    """What the last release shipped."""

    version: str
    state: int
    lake: int
    duckdb: str


def mark_of(sql: str) -> tuple[str, str] | None:
    """``("one", reason)`` or ``("two", reason)``, or None when unmarked."""
    match = MARK.search(sql)
    return (match.group(1), match.group(2).strip()) if match else None


def looks_destructive(sql: str) -> bool:
    """Whether a statement drops a stored table or column or rewrites rows.
    Tables the script made itself and trigger bodies do not count."""
    body = _TRIGGER.sub("", _COMMENT.sub("", sql))
    made: set[str] = set()
    for statement in (s.strip() for s in body.split(";")):
        created = _CREATED.match(statement)
        dropped = _DROPPED.match(statement)
        if created:
            made.add(created.group(1).lower())
        elif (dropped and dropped.group(1).lower() not in made) or _REWRITES.match(statement):
            return True
    return False


def baselines(root: Path) -> list[Baseline]:
    """Every stored release, oldest first."""
    found = []
    for path in (root / "tests" / "fixtures" / "releases").glob("*/release.json"):
        raw = json.loads(path.read_text(encoding="utf-8"))
        found.append(Baseline(raw["version"], raw["state"], raw["lake"], raw["duckdb"]))
    return sorted(found, key=lambda b: tuple(int(p) for p in b.version.split(".")))


def migrations_after(root: Path, base: Baseline) -> list[Migration]:
    out = []
    for store, folder in STORES.items():
        floor = getattr(base, store)
        for path in sorted((root / "src" / "stonks" / "store" / folder).glob("*.sql")):
            number = int(path.stem.split("_", 1)[0])
            if number > floor:
                out.append(Migration(store, number, path))
    return out


def section(changelog: str, name: str) -> str | None:
    """The body of ``## [name]``, as the release workflow cuts it."""
    lines = changelog.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(f"## [{name}]")), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## [")), len(lines))
    return "\n".join(lines[start + 1 : end])


def one_way_part(text: str) -> str:
    """The text under the one-way heading, up to the next heading."""
    if HEADING not in text:
        return ""
    return re.split(r"^#{2,3} ", text.split(HEADING, 1)[1], maxsplit=1, flags=re.MULTILINE)[0]


def locked_duckdb(root: Path) -> str:
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    return next(p["version"] for p in lock["package"] if p["name"] == "duckdb")


def missing_marks(
    part: str, migrations: Iterable[Migration], *, old_duckdb: str, new_duckdb: str
) -> Iterator[str]:
    for migration in migrations:
        mark = mark_of(migration.path.read_text(encoding="utf-8"))
        if mark and mark[0] == "one" and migration.label not in part:
            yield f'{migration.label} is one-way but "{HEADING}" does not name it ({mark[1]})'
    major = new_duckdb.split(".", 1)[0]
    if major != old_duckdb.split(".", 1)[0] and f"DuckDB {major}" not in part:
        yield (
            f"lake files move from DuckDB {old_duckdb} to {new_duckdb}, which the previous "
            f'release cannot open, but "{HEADING}" does not name DuckDB {major}'
        )


def check(root: Path, release: str | None = None) -> tuple[list[str], list[str]]:
    """``(errors, warnings)`` for the next release, or for ``release``."""
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    name = release or "Unreleased"
    text = section(changelog, name)
    if text is None and "-" in name:  # a pre-release may ship without its own section
        name = "Unreleased"
        text = section(changelog, name)
    older = [b for b in baselines(root) if b.version != release]
    if not older:
        return ["tests/fixtures/releases holds no earlier release to compare with"], []
    base = older[-1]
    new = migrations_after(root, base)
    errors, warnings = [], []
    if text is None and new:
        errors.append(f"CHANGELOG.md has no [{name}] section, but {len(new)} migrations are new")
    errors += missing_marks(
        one_way_part(text or ""), new, old_duckdb=base.duckdb, new_duckdb=locked_duckdb(root)
    )
    for migration in new:
        sql = migration.path.read_text(encoding="utf-8")
        if mark_of(sql) is None and looks_destructive(sql):
            (errors if release else warnings).append(
                f"{migration.label} drops or rewrites stored data: add a "
                '"-- one-way: <reason>" or "-- two-way: <reason>" comment to '
                f"{migration.path.name}"
            )
    return errors, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--release", help="check this version's section instead of [Unreleased]")
    args = parser.parse_args(argv)
    errors, warnings = check(args.root, args.release)
    for warning in warnings:
        print(f"::warning::{warning}")
    for error in errors:
        print(f"::error::{error}")
    print(f"one-way migrations: {len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
