"""Flaky tests in quarantine (REQ-QUAL-TEST-11)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import quarantine

ROOT = Path(__file__).resolve().parents[2]

GOOD = """
[[test]]
id = "tests/unit/test_a.py::test_one"
issue = "https://github.com/example/stonks/issues/12"
first_flaky = 2026-12-14
quarantined = 2026-12-15
reason = "Times out on a busy runner"
"""


def _write(tmp_path: Path, text: str) -> Path:
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_a.py").write_text("def test_one(): pass\n")
    path = tmp_path / "tests" / "quarantine.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_complete_entry_has_no_problem(tmp_path):
    path = _write(tmp_path, GOOD)
    entries = quarantine.load(path)
    assert [e.id for e in entries] == ["tests/unit/test_a.py::test_one"]
    assert quarantine.problems(entries, tmp_path) == []


def test_an_entry_without_an_issue_is_refused(tmp_path):
    path = _write(
        tmp_path, GOOD.replace('issue = "https://github.com/example/stonks/issues/12"', "")
    )
    [problem] = quarantine.problems(quarantine.load(path), tmp_path)
    assert "issue" in problem


def test_an_issue_must_be_a_link_or_a_number(tmp_path):
    path = _write(tmp_path, GOOD.replace("https://github.com/example/stonks/issues/12", "soon"))
    [problem] = quarantine.problems(quarantine.load(path), tmp_path)
    assert "issue" in problem
    numbered = _write(
        tmp_path / "n", GOOD.replace("https://github.com/example/stonks/issues/12", "#12")
    )
    assert quarantine.problems(quarantine.load(numbered), tmp_path / "n") == []


def test_a_test_quarantined_more_than_a_day_late_is_refused(tmp_path):
    path = _write(tmp_path, GOOD.replace("quarantined = 2026-12-15", "quarantined = 2026-12-17"))
    [problem] = quarantine.problems(quarantine.load(path), tmp_path)
    assert "within a day" in problem


def test_an_entry_for_a_missing_file_or_twice_is_refused(tmp_path):
    path = _write(tmp_path, GOOD + GOOD.replace("test_a.py", "test_gone.py"))
    problems = quarantine.problems(quarantine.load(path), tmp_path)
    assert any("test_gone.py" in p for p in problems)
    twice = _write(tmp_path / "t", GOOD + GOOD)
    assert any("twice" in p for p in quarantine.problems(quarantine.load(twice), tmp_path / "t"))


def test_the_release_check_wants_an_empty_list(tmp_path, capsys):
    path = _write(tmp_path, GOOD)
    assert quarantine.main(["check", "--file", str(path), "--root", str(tmp_path)]) == 0
    assert (
        quarantine.main(["check", "--release", "--file", str(path), "--root", str(tmp_path)]) == 1
    )
    assert "test_one" in capsys.readouterr().out
    empty = _write(tmp_path / "e", "")
    assert (
        quarantine.main(["check", "--release", "--file", str(empty), "--root", str(tmp_path / "e")])
        == 0
    )


@pytest.mark.parametrize(
    ("nodeid", "matches"),
    [
        ("tests/unit/test_a.py::test_one", True),
        ("tests/unit/test_a.py::test_one[case]", True),
        ("tests/unit/test_a.py::test_one_more", False),
        ("tests/unit/test_b.py::test_one", False),
    ],
)
def test_an_entry_covers_its_test_and_its_cases(nodeid, matches):
    entry = quarantine.Entry(
        id="tests/unit/test_a.py::test_one",
        issue="#1",
        first_flaky=None,
        quarantined=None,
        reason="",
    )
    assert entry.covers(nodeid) is matches


def test_the_committed_list_is_in_order():
    entries = quarantine.load(ROOT / quarantine.QUARANTINE_FILE)
    assert quarantine.problems(entries, ROOT) == []


class _Item:
    def __init__(self, nodeid: str) -> None:
        self.nodeid = nodeid
        self.markers: list[pytest.MarkDecorator] = []

    def add_marker(self, marker: pytest.MarkDecorator) -> None:
        self.markers.append(marker)


def test_a_quarantined_test_still_runs_but_cannot_fail_the_run():
    """xfail, not strict and not skipped: the test runs, a failure is
    reported as xfailed and a pass as xpassed, so the issue keeps its data."""
    entry = quarantine.Entry(
        id="tests/unit/test_a.py::test_one",
        issue="#7",
        first_flaky=None,
        quarantined=None,
        reason="flaky",
    )
    hit, other = _Item("tests/unit/test_a.py::test_one[x]"), _Item("tests/unit/test_a.py::test_two")
    assert quarantine.mark_items([hit, other], [entry]) == 1
    [marker] = hit.markers
    assert marker.mark.name == "xfail"
    assert marker.mark.kwargs["strict"] is False
    assert marker.mark.kwargs.get("run", True) is True
    assert "#7" in marker.mark.kwargs["reason"]
    assert other.markers == []


def test_the_root_conftest_applies_the_quarantine():
    conftest = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "quarantine.mark_items(" in conftest


def test_ci_and_the_release_run_the_check():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "python3 -m tools.quarantine check" in ci
    assert "python3 -m tools.quarantine check --release" in release
