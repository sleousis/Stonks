"""The shape of one note and the folder it is found in.

A note is a TOML file named ``<date>-<slug>.toml``. The name gives the id
and the day, so the fields hold only what a person reads::

    kind = "new"            # new, better or fixed
    link = "/orders"        # optional, a page in the console
    audience = "admins"     # optional, everyone by default
    version = "1.0.0"       # only on the note that announces a release

    [title]
    en = "..."
    el = "..."

    [body]
    en = "..."
    el = "..."
"""

from __future__ import annotations

import re
import tomllib
from datetime import date
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

from stonks.logging import get_logger

_log = get_logger("stonks.whats_new")

#: Where the shipped notes live.
NOTES_DIR = Path(__file__).parent / "notes"

NoteKind = Literal["new", "better", "fixed"]
Audience = Literal["everyone", "admins"]

_NAME = re.compile(r"^(?P<day>\d{4}-\d{2}-\d{2})-[a-z0-9]+(?:-[a-z0-9]+)*$")
_KIND_ORDER: dict[str, int] = {"new": 0, "better": 1, "fixed": 2}

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class LocalizedText(BaseModel):
    """The same text in every language of the console."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    en: Text
    el: Text


class Note(BaseModel):
    """One change, told to the person who uses it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    date: date
    kind: NoteKind
    title: LocalizedText
    body: LocalizedText
    audience: Audience = "everyone"
    #: A page in the console, never an outside address.
    link: Annotated[str, StringConstraints(pattern=r"^/([a-z0-9-]+(/[a-z0-9-]+)*)?$")] | None = None
    #: The release this note announces. Most updates have no version.
    version: Annotated[str, StringConstraints(pattern=r"^\d+\.\d+\.\d+$")] | None = None


def read_note(path: Path) -> Note:
    """One file as a note. Raises ``ValueError`` when the name or a field is wrong."""
    found = _NAME.match(path.stem)
    if found is None:
        raise ValueError(f"{path.name}: name it <YYYY-MM-DD>-<short-slug>.toml")
    fields: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
    for key in ("id", "date"):
        if key in fields:
            raise ValueError(f"{path.name}: {key} comes from the file name")
    return Note(id=path.stem, date=date.fromisoformat(found["day"]), **fields)


def load_notes(folder: Path = NOTES_DIR) -> tuple[Note, ...]:
    """Every readable note, newest first. On one day a release leads, then
    new, better and fixed. A broken file is left out with a warning: the page
    must open whatever a build shipped (the unit tests catch the file first)."""
    notes: list[Note] = []
    for path in sorted(folder.glob("*.toml")):
        try:
            notes.append(read_note(path))
        except (OSError, ValueError, TypeError) as exc:
            _log.warning("whats_new.note_skipped", note=path.name, error=str(exc))
    return tuple(
        sorted(
            notes,
            key=lambda n: (-n.date.toordinal(), n.version is None, _KIND_ORDER[n.kind], n.id),
        )
    )


@cache
def shipped_notes() -> tuple[Note, ...]:
    """The notes of this build, read once: they cannot change while it runs."""
    return load_notes()
