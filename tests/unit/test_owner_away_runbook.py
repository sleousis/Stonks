"""The owner-away page (REQ-OPS-ABS-3): one printed page for a person with no
technical knowledge, and nothing personal in a public repository."""

from __future__ import annotations

import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs"
PAGE = (DOCS / "runbooks" / "owner-away.md").read_text(encoding="utf-8")


def test_it_answers_the_four_questions():
    headings = re.findall(r"^## (.+)$", PAGE, flags=re.M)
    assert headings == [
        "Stop trading in Stonks",
        "If Stonks does not open, stop at the broker",
        "What keeps running by itself",
        "What not to touch",
        "Fill in by hand after printing",
    ]


def test_it_fits_one_printed_page():
    assert len(re.findall(r"\S+", PAGE)) <= 480
    # A printed line holds about 95 characters, and an A4 page about 60 lines.
    lines = sum(1 + len(line) // 95 for line in PAGE.splitlines() if line.strip())
    assert lines <= 50


def test_it_needs_no_command_and_no_technical_word():
    assert "`" not in PAGE
    for word in ("docker", "terminal", "server", "API", "gateway", "database", "halt", "TWS"):
        assert not re.search(rf"\b{word}\b", PAGE, flags=re.I), word


def test_it_holds_no_contact_details():
    assert "@" not in PAGE
    assert not re.search(r"\+?\d[\d ()-]{6,}\d", PAGE)


def test_the_runbook_list_links_it():
    assert "runbooks/owner-away.md" in (DOCS / "operations.md").read_text(encoding="utf-8")
