"""The requirements traceability check (tools/requirements_check.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import requirements_check as rc

HEADER = "| ID | Requirement | Priority | Status | Evidence or gap | Source |\n|---|---|---|---|---|---|\n"


def write(folder: Path, name: str, body: str) -> Path:
    path = folder / name
    path.write_text(body, encoding="utf-8")
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "src" / "stonks" / "auth").mkdir(parents=True)
    (tmp_path / "src" / "stonks" / "auth" / "service.py").write_text("", encoding="utf-8")
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_auth.py").write_text("", encoding="utf-8")
    (tmp_path / "docs" / "requirements").mkdir(parents=True)
    return tmp_path


def test_split_row_keeps_escaped_pipes():
    cells = rc.split_row("| REQ-ADV-OPT-1 | id `<C\\|P>` | must | new | gap | src |")
    assert cells == ["REQ-ADV-OPT-1", "id `<C\\|P>`", "must", "new", "gap", "src"]


def test_parse_reads_rows_from_every_id_table(repo: Path):
    path = write(
        repo / "docs" / "requirements",
        "acct.md",
        "# Accounts\n\n" + HEADER + "| REQ-ACCT-ID-1 | Three roles. | must | new | none | AM |\n\n"
        "Text between tables.\n\n"
        + HEADER
        + "| REQ-ACCT-ID-2 | Admin creates users. | should | partial | gap | AM |\n",
    )
    rows = rc.parse_file(path)
    assert [r.req_id for r in rows] == ["REQ-ACCT-ID-1", "REQ-ACCT-ID-2"]
    assert rows[0].priority == "must"
    assert rows[1].status == "partial"
    assert rows[1].line == 11


def test_parse_ignores_tables_without_an_id_column(repo: Path):
    path = write(
        repo / "docs" / "requirements", "ux.md", "| Where | Replace with |\n|---|---|\n| a | b |\n"
    )
    assert rc.parse_file(path) == []


def test_status_and_priority_may_carry_a_note(repo: Path):
    path = write(
        repo / "docs" / "requirements",
        "univ.md",
        HEADER
        + "| REQ-UNIV-SET-1 | X. | must (raised from should) | existing: `src/stonks/auth/service.py:3` | e | s |\n",
    )
    (row,) = rc.parse_file(path)
    assert row.priority == "must"
    assert row.status == "existing"


def test_a_file_without_a_status_column_has_no_status(repo: Path):
    path = write(
        repo / "docs" / "requirements",
        "assistant-chat.md",
        "| ID | Requirement | Priority | Source |\n|---|---|---|---|\n| CHAT-CONV-2 | Enter sends. | must | existing |\n",
    )
    (row,) = rc.parse_file(path)
    assert row.status is None


def test_check_flags_bad_ids_duplicates_priorities_and_statuses(repo: Path):
    folder = repo / "docs" / "requirements"
    write(
        folder,
        "acct.md",
        HEADER
        + "| REQ-ACCT-ID-1 | A. | must | new | none | s |\n"
        + "| REQ-ACCT-ID-1 | B. | must | new | none | s |\n"
        + "| REQ-ACCT-ID-next | C. | must | new | none | s |\n"
        + "| REQ-ACCT-ID-3 | D. | maybe | new | none | s |\n"
        + "| REQ-ACCT-ID-4 | E. | must | planned | none | s |\n"
        + "| REQ-ACCT-ID-5 | F. | must | new |\n",
    )
    report = rc.check(folder, repo)
    text = "\n".join(report.errors)
    assert "duplicate ID REQ-ACCT-ID-1" in text
    assert "bad ID REQ-ACCT-ID-next" in text
    assert "bad priority 'maybe'" in text
    assert "bad status 'planned'" in text
    assert "REQ-ACCT-ID-5" in text and "columns" in text


def test_check_flags_an_id_from_another_area(repo: Path):
    folder = repo / "docs" / "requirements"
    write(folder, "acct.md", HEADER + "| REQ-UX-ID-1 | A. | must | new | none | s |\n")
    report = rc.check(folder, repo)
    assert any("belongs to area UX" in e for e in report.errors)


def test_existing_rows_must_cite_a_path_that_exists(repo: Path):
    folder = repo / "docs" / "requirements"
    write(
        folder,
        "acct.md",
        "`svc` = `src/stonks/auth/service.py`\n\n"
        + HEADER
        + "| REQ-ACCT-ID-1 | A. | must | existing | `src/stonks/auth/service.py:10-20` | s |\n"
        + "| REQ-ACCT-ID-2 | B. | must | existing | `svc:866-901` | s |\n"
        + "| REQ-ACCT-ID-3 | C. | must | existing | `test_auth.py::test_x` | s |\n"
        + "| REQ-ACCT-ID-4 | D. | must | existing | `src/stonks/gone.py:1` | s |\n"
        + "| REQ-ACCT-ID-5 | E. | must | existing | the code does it | s |\n"
        + "| REQ-ACCT-ID-6 | F. | must | new | `src/stonks/gone.py` | s |\n",
    )
    report = rc.check(folder, repo)
    flagged = {
        f"REQ-ACCT-ID-{n}"
        for n in range(1, 7)
        if any(f"REQ-ACCT-ID-{n} " in e for e in report.errors)
    }
    assert flagged == {"REQ-ACCT-ID-4", "REQ-ACCT-ID-5"}


def test_counts_per_file_and_total(repo: Path):
    folder = repo / "docs" / "requirements"
    write(
        folder,
        "acct.md",
        HEADER
        + "| REQ-ACCT-ID-1 | A. | must | new | none | s |\n"
        + "| REQ-ACCT-ID-2 | B. | should | partial | none | s |\n"
        + "| REQ-ACCT-ID-3 | C. | goal | new | none | s |\n",
    )
    write(folder, "README.md", "# Index\n")
    report = rc.check(folder, repo)
    counts = report.counts["acct.md"]
    assert counts.total == 2
    assert counts.priority == {"must": 1, "should": 1, "could": 0}
    assert counts.status == {"existing": 0, "partial": 1, "new": 1, "n/a": 0}
    assert report.total.total == 2


def test_the_decisions_log_is_not_an_area(repo: Path):
    folder = repo / "docs" / "requirements"
    write(folder, "acct.md", HEADER + "| REQ-ACCT-ID-1 | A. | must | new | none | s |\n")
    write(
        folder,
        "decisions.md",
        "| ID | Decision | Date | Changes |\n|---|---|---|---|\n"
        "| S1 | Trader by default. | 2026-12-06 | REQ-ACCT-REG-4 |\n",
    )
    report = rc.check(folder, repo)
    assert report.errors == []
    assert list(report.counts) == ["acct.md"]


def test_totals_table_lists_every_area_and_a_total(repo: Path):
    folder = repo / "docs" / "requirements"
    write(folder, "acct.md", HEADER + "| REQ-ACCT-ID-1 | A. | must | new | none | s |\n")
    table = rc.totals_table(rc.check(folder, repo))
    assert "| [ACCT](acct.md) |" in table
    assert "| **Total** |" in table


def test_the_command_prints_the_totals_and_writes_nothing(
    repo: Path, capsys: pytest.CaptureFixture[str]
):
    """Stored totals made every PR that finished a row conflict with the others."""
    folder = repo / "docs" / "requirements"
    write(folder, "acct.md", HEADER + "| REQ-ACCT-ID-1 | A. | must | new | none | s |\n")
    readme = write(folder, "README.md", "# Platform requirements\n\nWritten by hand.\n")
    assert rc.main(["--root", str(repo)]) == 0
    assert "| [ACCT](acct.md) | acct | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |" in capsys.readouterr().out
    assert readme.read_text(encoding="utf-8") == "# Platform requirements\n\nWritten by hand.\n"


@pytest.mark.parametrize("markers", [True, False])
def test_totals_stored_in_the_readme_are_an_error(repo: Path, markers: bool):
    """A merge that keeps the old table would bring the conflicts back."""
    folder = repo / "docs" / "requirements"
    write(folder, "acct.md", HEADER + "| REQ-ACCT-ID-1 | A. | must | new | none | s |\n")
    table = rc.totals_table(rc.check(folder, repo))
    if markers:
        table = "<!-- requirements-index:start -->\n<!-- requirements-index:end -->"
    write(folder, "README.md", f"# R\n\n{table}\n")
    (error,) = rc.check(folder, repo).errors
    assert error.startswith("README.md:3 stores the generated totals")


def test_the_shipped_requirements_pass():
    root = Path(__file__).resolve().parents[2]
    report = rc.check(root / "docs" / "requirements", root)
    assert report.errors == []
    assert report.total.total > 0


def test_a_shortened_path_matches_the_tail_of_a_repo_path(repo: Path):
    index = rc.PathIndex(repo)
    assert index.exists("auth/service.py")
    assert index.exists("src/auth/service.py")
    assert index.exists("tests/unit/")
    assert not index.exists("auth/gone.py")


def test_cited_paths_reads_bare_paths_prefix_legends_and_abbreviations():
    legend = {"tu/": "tests/unit/", "T-api": "tests/integration/app/test_api_auth.py"}
    row = "| X | y | must | existing | `tu/test_pnl.py:3`, docs/ui.md Accessibility, T-api `test_x`, CLAUDE.md | s |"
    assert rc.cited_paths(row, legend) == [
        "tests/unit/test_pnl.py",
        "docs/ui.md",
        "CLAUDE.md",
        "tests/integration/app/test_api_auth.py",
    ]
