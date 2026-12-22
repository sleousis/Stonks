"""The threat model check (REQ-QUAL-THR-1, -2, -3)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from tools import threat_check
from tools.threat_check import REQUIRED, check, main, model, uncovered, with_coverage

TODAY = date(2026, 12, 14)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "test_a.py").write_text(
        "def test_one():\n    pass\n\n\nasync def test_two():\n    pass\n", encoding="utf-8"
    )
    return tmp_path


def threat(number: int, title: str, *, reach: str = "order", rows: str | None = None) -> str:
    row = "| A code is asked | order | `test_a.py::test_one` |" if rows is None else rows
    return (
        f"### T{number}. {title}\n\n**Could reach:** {reach}\n\nWhat happens.\n\n"
        f"| Control | Stops | Test |\n|---|---|---|\n{row}\n\n**Risk left:** A little.\n"
    )


def page(first: str | None = None, gaps: str = "") -> str:
    """A good page, with the first threat and the gaps table replaced."""
    parts = [threat(n, title) for n, title in enumerate(REQUIRED, 1)]
    if first is not None:
        parts[0] = first
    table = "| Gap | Threats | Harm | What is missing | What would close it | State |\n"
    text = (
        f"{threat_check.START}\n{threat_check.END}\n\n"
        + "\n".join(parts)
        + f"\n## Open gaps\n\n{table}|---|---|---|---|---|---|\n{gaps}\n"
    )
    return with_coverage(text)


def gap(state: str = "open", *, threats: str = "T1", harm: str = "order") -> str:
    return f"| G1 | {threats} | {harm} | No lock | A lock | {state} |"


def test_the_twelve_named_threats_are_required():
    assert len(REQUIRED) == 12


def test_a_whole_page_passes(root):
    assert check(page(), root) == []


@pytest.mark.parametrize(
    ("first", "words"),
    [
        ("", "has no section"),
        (threat(1, REQUIRED[0], reach="order, fame"), "fame"),
        (threat(1, REQUIRED[0], reach="order, data"), "nothing covers data"),
        (threat(1, REQUIRED[0], rows="| Trust | order | none |"), "names no test"),
        (threat(1, REQUIRED[0], rows="| A | order | `test_a.py::test_gone` |"), "test_gone"),
        (threat(1, REQUIRED[0], rows="| A | order | `gone.py::test_one` |"), "gone.py"),
        (threat(1, REQUIRED[0], rows="| A | data | `test_a.py::test_one` |"), "cannot reach"),
        (threat(1, REQUIRED[0]).replace("A little.", ""), "risk is left"),
        (threat(1, REQUIRED[0]) + threat(1, "Again"), "listed twice"),
    ],
)
def test_a_bad_threat_is_named(root, first, words):
    problems = check(page(first), root)
    assert any(words in p for p in problems), problems


def test_a_test_may_be_async(root):
    row = "| A | order | `test_a.py::test_two` |"
    assert check(page(threat(1, REQUIRED[0], rows=row)), root) == []


def test_a_threat_with_no_control_must_be_a_listed_gap(root):
    bare = threat(1, REQUIRED[0], rows="")
    assert any("nothing covers order" in p for p in check(page(bare), root))
    listed = page(bare, gap())
    assert check(listed, root) == []
    assert uncovered(model(listed), TODAY) == [("T1", "order")]


def test_only_an_owner_acceptance_with_a_reason_and_dates_covers_a_gap(root):
    bare = threat(1, REQUIRED[0], rows="")
    good = "accepted by the owner on 2026-12-14, review by 2027-12-14: the PC is at home"
    accepted = page(bare, gap(good))
    assert check(accepted, root) == []
    assert uncovered(model(accepted), TODAY) == []
    # Past its review date it counts as open again.
    assert uncovered(model(accepted), date(2027, 12, 15)) == [("T1", "order")]
    for bad in (
        "accepted",
        "accepted by the owner on 2026-12-14: fine",
        "accepted by the owner on 2026-12-14, review by 2026-12-01: fine",
        "accepted by the owner on 2026-99-14, review by 2027-12-14: fine",
    ):
        assert any("G1" in p for p in check(page(bare, gap(bad)), root)), bad


def test_a_gap_names_threats_and_harms_that_exist(root):
    assert any("T99" in p for p in check(page(gaps=gap(threats="T99")), root))
    assert any("fame" in p for p in check(page(gaps=gap(harm="fame")), root))
    twice = f"{gap()}\n{gap()}"
    assert any("listed twice" in p for p in check(page(gaps=twice), root))


def test_the_coverage_table_must_match_the_sections(root):
    stale = page().replace("| tested |", "| gap |", 1)
    assert any("--write" in p for p in check(stale, root))


def test_the_repository_page_passes(capsys):
    assert main([]) == 0, capsys.readouterr().out
