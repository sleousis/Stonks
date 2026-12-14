"""The ASVS checklist check (REQ-QUAL-SEC-1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import asvs_check
from tools.asvs_check import ITEMS, check, main

REPO = Path(__file__).resolve().parents[2]


def page(
    rows: dict[str, str] | None = None, *, review: str = "for release 1.1.0 on 2026-12-13"
) -> str:
    """A page with a good row for every item, some replaced (or dropped with "")."""
    lines = [f"Last review: {review}.", ""]
    for item, level in ITEMS.items():
        row = (rows or {}).get(item, f"| {item} | L{level} | Asks | met | `code.py` |")
        if row:
            lines.append(row)
    return "\n".join(lines)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "code.py").write_text("x = 1\n", encoding="utf-8")
    return tmp_path


def test_every_level_1_and_2_item_of_asvs_5_is_known():
    assert len(ITEMS) == 253
    assert sum(level == 1 for level in ITEMS.values()) == 70


def test_a_full_page_passes(root):
    assert check(page(), root) == []


@pytest.mark.parametrize(
    ("row", "words"),
    [
        ("", "has no row"),
        ("| 1.1.1 | L1 | Asks | met | `code.py` |", "is level 2"),
        ("| 1.1.1 | L2 | Asks | maybe | `code.py` |", "status"),
        ("| 1.1.1 | L2 | Asks | met | trust me |", "names no code or test"),
        ("| 1.1.1 | L2 | Asks | met | `gone.py` |", "gone.py"),
        ("| 1.1.1 | L2 | Asks | gap |  |", "says nothing"),
        ("| 1.1.1 | L2 | Asks | n/a |  |", "says nothing"),
        ("| 1.1.1 | L2 | Asks |", "five cells"),
    ],
)
def test_a_bad_row_is_named(root, row, words):
    problems = check(page({"1.1.1": row}), root)
    assert len(problems) == 1
    assert "1.1.1" in problems[0]
    assert words in problems[0]


def test_a_second_row_and_an_unknown_item_are_refused(root):
    extra = "\n| 1.1.1 | L2 | Asks | met | `code.py` |\n| 99.1.1 | L2 | Asks | met | `code.py` |"
    problems = check(page() + extra, root)
    assert any("1.1.1" in p and "twice" in p for p in problems)
    assert any("99.1.1" in p for p in problems)


def test_a_release_needs_a_review_for_that_version(root):
    assert check(page(), root, release="1.1.0") == []
    assert any("1.2.0" in p for p in check(page(), root, release="1.2.0"))
    later = page(review="after release 1.1.0 on 2026-12-13")
    assert check(later, root) == []
    assert any("1.1.0" in p for p in check(later, root, release="1.1.0"))
    assert any("Last review" in p for p in check(page(review=""), root))


def test_the_repository_page_passes(capsys):
    assert main([]) == 0, capsys.readouterr().out
    assert asvs_check.PAGE.is_relative_to(REPO)
