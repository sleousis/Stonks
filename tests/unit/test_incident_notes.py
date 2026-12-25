"""REQ-OPS-XC-10: every incident note under ``docs/incidents/`` is dated and
has the five sections (what, impact, cause, fix, follow-up)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "docs" / "incidents"
SECTIONS = ("## What happened", "## Impact", "## Cause", "## Fix", "## Follow-up")
NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9-]+\.md$")
NOT_NOTES = {"README.md", "TEMPLATE.md"}


def _missing(text: str) -> list[str]:
    return [s for s in SECTIONS if not re.search(rf"^{re.escape(s)}\s*$", text, re.MULTILINE)]


def test_the_template_has_every_section():
    assert _missing((FOLDER / "TEMPLATE.md").read_text(encoding="utf-8")) == []


def test_every_note_is_dated_and_complete():
    for path in FOLDER.glob("*.md"):
        if path.name in NOT_NOTES:
            continue
        assert NAME.match(path.name), f"{path.name}: name it YYYY-MM-DD-short-name.md"
        assert _missing(path.read_text(encoding="utf-8")) == [], path.name


def test_the_check_catches_a_note_without_a_section():
    assert _missing("# x\n\n## What happened\n\n## Impact\n") == [
        "## Cause",
        "## Fix",
        "## Follow-up",
    ]
