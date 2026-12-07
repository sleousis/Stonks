"""Refreshing tools/test_durations.json from CI junit reports (``tools/ci_durations.py``)."""

from __future__ import annotations

import json
from pathlib import Path

from tools import ci_durations

KNOWN = {
    "tests/unit/test_a.py",
    "tests/unit/test_b.py",
    "tests/integration/api/test_c.py",
    "tests/e2e/test_journeys.py",
}


def _junit(path: Path, cases: list[tuple[str, float]]) -> Path:
    rows = "".join(
        f'<testcase classname="{c}" name="t{i}" time="{t}"/>' for i, (c, t) in enumerate(cases)
    )
    path.write_text(
        f'<?xml version="1.0"?><testsuites><testsuite name="pytest">{rows}</testsuite></testsuites>'
    )
    return path


def test_classname_maps_to_its_module_file():
    assert ci_durations.module_file("tests.unit.test_a", KNOWN) == "tests/unit/test_a.py"
    assert ci_durations.module_file("tests.unit.test_a.TestThing", KNOWN) == "tests/unit/test_a.py"
    assert (
        ci_durations.module_file("tests.integration.api.test_c.TestX.TestY", KNOWN)
        == "tests/integration/api/test_c.py"
    )
    assert ci_durations.module_file("tests.unit.test_gone", KNOWN) is None


def test_sums_test_time_per_file(tmp_path):
    report = _junit(
        tmp_path / "junit-python-1.xml",
        [("tests.unit.test_a", 1.25), ("tests.unit.test_a.TestK", 2.0), ("tests.unit.test_b", 0.5)],
    )
    assert ci_durations.file_seconds([report], KNOWN) == {
        "tests/unit/test_a.py": 3.25,
        "tests/unit/test_b.py": 0.5,
    }


def test_e2e_files_take_their_time_from_the_e2e_suite_only(tmp_path):
    """The Python shards collect and skip the journeys, so their ~0 s must not win."""
    py = _junit(
        tmp_path / "junit-python-2.xml",
        [("tests.e2e.test_journeys", 0.0), ("tests.unit.test_a", 1.0)],
    )
    e2e = _junit(tmp_path / "junit-e2e-1.xml", [("tests.e2e.test_journeys", 120.0)])
    assert ci_durations.file_seconds([py, e2e], KNOWN) == {
        "tests/e2e/test_journeys.py": 120.0,
        "tests/unit/test_a.py": 1.0,
    }


def test_per_test_overhead_is_added_for_each_case_of_its_suite(tmp_path):
    """A shard's wall time also pays a fixed cost per test (xdist hand-off,
    coverage) that junit does not time, so a file of many quick tests weighs
    more than its summed time."""
    py = _junit(
        tmp_path / "junit-python-1.xml",
        [("tests.unit.test_a", 1.0), ("tests.unit.test_a", 0.0), ("tests.unit.test_b", 2.0)],
    )
    e2e = _junit(tmp_path / "junit-e2e-1.xml", [("tests.e2e.test_journeys", 10.0)])
    got = ci_durations.file_seconds([py, e2e], KNOWN, overhead={"python": 0.5})
    assert got == {
        "tests/unit/test_a.py": 2.0,
        "tests/unit/test_b.py": 2.5,
        "tests/e2e/test_journeys.py": 10.0,
    }


def test_refresh_weighs_python_tests_with_the_measured_overhead():
    assert ci_durations.PER_TEST_SECONDS["python"] > 0
    assert "e2e" not in ci_durations.PER_TEST_SECONDS


def test_python_suite_without_e2e_report_drops_skipped_journeys(tmp_path):
    py = _junit(
        tmp_path / "junit-python-1.xml",
        [("tests.e2e.test_journeys", 0.0), ("tests.unit.test_a", 1.0)],
    )
    assert ci_durations.file_seconds([py], KNOWN) == {"tests/unit/test_a.py": 1.0}


def test_merge_keeps_old_numbers_for_files_without_a_new_one(tmp_path):
    old = {"tests/unit/test_a.py": 9.0, "tests/unit/test_b.py": 4.0, "tests/unit/test_gone.py": 7.0}
    new = {"tests/unit/test_a.py": 3.0}
    assert ci_durations.merge(old, new, KNOWN) == {
        "tests/unit/test_a.py": 3.0,
        "tests/unit/test_b.py": 4.0,
    }


def test_write_is_sorted_and_rounded(tmp_path):
    out = tmp_path / "d.json"
    ci_durations.write(out, {"tests/z.py": 1.26, "tests/a.py": 10.04})
    text = out.read_text()
    assert json.loads(text) == {"tests/a.py": 10.0, "tests/z.py": 1.3}
    assert text.index("tests/a.py") < text.index("tests/z.py")
    assert text.endswith("\n")


def test_refresh_from_downloaded_reports(tmp_path, monkeypatch):
    root = tmp_path
    for name in KNOWN:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("")
    (root / "tools").mkdir()
    reports = tmp_path / "dl"
    reports.mkdir()
    _junit(reports / "junit-python-1.xml", [("tests.unit.test_a", 2.0)])

    calls: list[list[str]] = []

    def fake_download(run_ids: list[str], dest: Path) -> list[Path]:
        calls.append(run_ids)
        return sorted(reports.glob("junit-*.xml"))

    monkeypatch.setattr(ci_durations, "download_reports", fake_download)
    monkeypatch.setattr(ci_durations, "latest_main_runs", lambda: ["111", "222"])
    assert ci_durations.main(["refresh"], root=root) == 0
    assert calls == [["111", "222"]]
    expected = round(2.0 + ci_durations.PER_TEST_SECONDS["python"], 1)
    assert json.loads((root / "tools" / "test_durations.json").read_text()) == {
        "tests/unit/test_a.py": expected
    }

    assert ci_durations.main(["refresh", "--run", "333"], root=root) == 0
    assert calls[-1] == ["333"]


def test_refresh_fails_when_no_reports_were_found(tmp_path, monkeypatch, capsys):
    (tmp_path / "tests").mkdir()
    monkeypatch.setattr(ci_durations, "download_reports", lambda run_ids, dest: [])
    assert ci_durations.main(["refresh", "--run", "1"], root=tmp_path) == 1
    assert "no junit" in capsys.readouterr().err


def test_main_rejects_an_unknown_command(capsys):
    assert ci_durations.main(["nope"]) == 2
