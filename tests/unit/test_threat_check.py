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


# ---- keeping it current (REQ-QUAL-THR-5) ---------------------------------------------


def test_a_review_older_than_a_year_is_named():
    from tools.threat_check import review_problems

    assert review_problems("Last review: 2026-12-14.\n", TODAY) == []
    assert review_problems("Last review: 2025-12-15.\n", TODAY) == []
    stale = review_problems("Last review: 2025-12-13.\n", TODAY)
    assert stale and "2025-12-13" in stale[0] and "a year" in stale[0]
    assert "Last review" in review_problems("No date here.\n", TODAY)[0]


def _change(path: str, *added: str, status: str = "M") -> tuple[str, str, tuple[str, ...]]:
    return (status, path, added)


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (
            _change("src/stonks/api/routers/x.py", "    dependencies=needs(Permission.PUBLIC),"),
            "open route",
        ),
        (_change("src/stonks/ingest/sources/newvendor.py", status="A"), "outside data source"),
        (_change("src/stonks/streaming/sources/feed.py", status="A"), "outside data source"),
        (_change(".env.example", "NEWVENDOR_API_KEY="), "secret"),
        (_change("deploy/pc/env.pc.example", "# STONKS_X_TOKEN=abc", "STONKS_X_TOKEN="), "secret"),
        (_change("src/stonks/execution/brokers/newbroker.py", status="A"), "place an order"),
        (_change("src/stonks/connections/providers/newbroker.py", status="A"), "place an order"),
        (
            _change(
                "src/stonks/api/routers/y.py", "    dependencies=needs(Permission.ORDER_LIVE),"
            ),
            "place an order",
        ),
    ],
)
def test_a_change_the_threat_model_must_follow_is_named(change, words):
    from tools.threat_check import changed_problems

    problems = changed_problems([change])
    assert len(problems) == 1 and words in problems[0], problems
    assert change[1] in problems[0]
    # The same change with the page updated passes.
    assert changed_problems([change, _change("docs/threat-model.md", "x")]) == []


@pytest.mark.parametrize(
    "change",
    [
        _change("src/stonks/api/routers/x.py", "    dependencies=needs(Permission.READ),"),
        _change("src/stonks/ingest/sources/eodhd.py", "    x = 1"),
        _change(".env.example", "# a comment"),
        _change("src/stonks/execution/brokers/simulated.py", "    y = 2"),
        _change("tests/unit/test_x.py", "Permission.PUBLIC", status="A"),
        _change("src/stonks/ingest/sources/old.py", status="D"),
    ],
)
def test_an_ordinary_change_needs_no_update(change):
    from tools.threat_check import changed_problems

    assert changed_problems([change]) == []


def test_changes_are_read_from_git(tmp_path):
    import subprocess

    from tools.threat_check import changes

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / ".env.example").write_text("A=\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "one")
    (tmp_path / ".env.example").write_text("A=\nB_KEY=\n", encoding="utf-8")
    (tmp_path / "new.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "two")
    mine = [("A", "new.py", ("x = 1",)), ("M", ".env.example", ("B_KEY=",))]
    assert sorted(changes("HEAD~1", root=tmp_path)) == mine

    # A threat model edit that landed on the base meanwhile is not this change's.
    git("branch", "work")
    git("checkout", "-q", "-b", "base", "HEAD~1")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "threat-model.md").write_text("x\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "three")
    git("checkout", "-q", "work")
    assert sorted(changes("base", root=tmp_path)) == mine
