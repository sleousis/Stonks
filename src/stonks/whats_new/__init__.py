"""What's new: short notes for the people who use Stonks.

Each note is one small file in :mod:`stonks.whats_new` ``notes/``, shipped
with the app, so the page can only show what the running build contains and
two pull requests never edit the same file. See CONTRIBUTING.md, "Tell
people what changed".
"""

from __future__ import annotations

from stonks.whats_new.notes import (
    NOTES_DIR,
    Audience,
    LocalizedText,
    Note,
    NoteKind,
    load_notes,
    read_note,
    shipped_notes,
)

__all__ = [
    "NOTES_DIR",
    "Audience",
    "LocalizedText",
    "Note",
    "NoteKind",
    "load_notes",
    "read_note",
    "shipped_notes",
]
