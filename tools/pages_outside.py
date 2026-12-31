"""Say which outside page about Stonks is behind the app (REQ-QUAL-MAINT-5).

The roadmap, the handbook and the deck are published outside this repository,
so nothing here can read them. ``docs/pages-outside.toml`` records the day
each one last matched the app. Every change people can see brings a What's
new note, so a note newer than that day is something the page does not show.

    uv run python -m tools.pages_outside                       # what is behind
    uv run python -m tools.pages_outside --strict              # and fail when a page is
    uv run python -m tools.pages_outside --refreshed handbook  # record a refresh today

The release checklist in CONTRIBUTING.md runs it.
"""

from __future__ import annotations

import argparse
import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "docs" / "pages-outside.toml"
NOTES = ROOT / "src" / "stonks" / "whats_new" / "notes"
_NOTE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(.+)\.toml$")
#: How many missing changes one line names.
SHOWN = 3


def matched_days(text: str) -> dict[str, date]:
    """Each page and the day it last matched the app."""
    out: dict[str, date] = {}
    for name, entry in tomllib.loads(text).items():
        day = entry.get("matched") if isinstance(entry, dict) else None
        if type(day) is not date:
            raise ValueError(f"{name}: matched is a day, for example 2026-12-29")
        out[name] = day
    return out


def note_days(names: Iterable[str]) -> list[tuple[date, str]]:
    """The day and short name of each What's new note, newest first."""
    found = [m for m in map(_NOTE.match, names) if m]
    return sorted(((date.fromisoformat(m[1]), m[2]) for m in found), reverse=True)


def behind(
    pages: Mapping[str, date], notes: Sequence[tuple[date, str]]
) -> dict[str, list[tuple[date, str]]]:
    """For each page that is behind, the changes it does not show."""
    missing = {name: [n for n in notes if n[0] > day] for name, day in pages.items()}
    return {name: found for name, found in missing.items() if found}


def refreshed(text: str, name: str, day: date) -> str:
    """``text`` with ``name`` recorded as matching the app on ``day``."""
    if name not in matched_days(text):
        raise ValueError(f"no page named {name}")
    return re.sub(
        rf"(^\[{re.escape(name)}\]\s*\nmatched = )\S+", rf"\g<1>{day.isoformat()}", text, flags=re.M
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--strict", action="store_true", help="exit 1 while a page is behind")
    parser.add_argument(
        "--refreshed", metavar="PAGE", help="record that PAGE matches the app today"
    )
    args = parser.parse_args(argv)
    text = RECORD.read_text(encoding="utf-8")
    if args.refreshed:
        try:
            text = refreshed(text, args.refreshed, datetime.now(UTC).date())
        except ValueError as exc:
            parser.error(str(exc))
        RECORD.write_text(text, encoding="utf-8", newline="\n")
    pages = matched_days(text)
    late = behind(pages, note_days(p.name for p in NOTES.iterdir()))
    for name, day in pages.items():
        missing = late.get(name)
        if not missing:
            print(f"{name}: matches the app ({day})")
            continue
        named = ", ".join(slug.replace("-", " ") for _, slug in missing[:SHOWN])
        print(f"{name}: last matched on {day}, changes since: {len(missing)}, newest: {named}")
    return 1 if late and args.strict else 0


if __name__ == "__main__":
    raise SystemExit(main())
