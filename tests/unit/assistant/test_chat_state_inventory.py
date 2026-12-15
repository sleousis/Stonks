"""The chat's state inventory (CHAT-STATE-8): every chat surface against
every state, and each cell names a test that exists, or says why the state
does not apply to that surface."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DOC = ROOT / "docs" / "design" / "assistant-chat-states.md"
STATES = ("empty", "loading", "partial", "error", "success", "stale", "offline", "disabled")
SURFACES = (
    "Chat list",
    "Transcript",
    "Composer",
    "Tool card",
    "Price chart widget",
    "Table widget",
    "Run card widget",
    "Empty result widget",
    "Draft card",
)
#: `path` "words from the test's name"
CITE = re.compile(r"`([^`]+)` \"([^\"]+)\"")


def _sections() -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            current = out.setdefault(line[3:].strip(), {})
        elif current is not None and line.startswith("| "):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cells and cells[0] in STATES:
                current[cells[0]] = cells[-1]
    return out


def test_every_surface_lists_every_state() -> None:
    sections = _sections()
    for surface in SURFACES:
        assert surface in sections, surface
        assert tuple(sections[surface]) == STATES, surface


def test_every_cell_names_a_test_that_exists_or_says_why_not() -> None:
    for surface, rows in _sections().items():
        for state, cell in rows.items():
            if cell.startswith("n/a: "):
                assert len(cell) > len("n/a: ") + 10, (surface, state)
                continue
            cites = CITE.findall(cell)
            assert cites, (surface, state, cell)
            for path, name in cites:
                file = ROOT / path
                assert file.is_file(), (surface, state, path)
                assert name in file.read_text(encoding="utf-8"), (surface, state, path, name)
