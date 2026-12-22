"""The weekly mutation run ends in time and always reports (REQ-QUAL-TEST-6).

Every weekly run up to 2026-12-20 hit the 6 hour job limit and wrote no
summary, so no issue could open. Now each target gets a share of the time and
a target that runs out of it reports the mutants it did test."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tools import mutation

ROOT = Path(__file__).resolve().parents[2]


def _result(target: mutation.Target, killed: int = 9, survived: int = 0, not_run: int = 0) -> dict:
    return {
        "target": target.name,
        "module": target.module,
        "area": target.area,
        "mutants": killed + survived,
        "not_run": not_run,
        "killed": killed,
        "survived": survived,
        "incompetent": 0,
        "surviving_percent": 100.0 * survived / (killed + survived),
        "survivors": [],
    }


def test_the_shares_of_all_targets_fit_in_the_time_given():
    # 10 targets, 4 at a time, are 3 rounds. Each round gets a third.
    assert mutation.share_seconds(10, jobs=4, max_minutes=300) == pytest.approx(100 * 60)
    assert mutation.share_seconds(1, jobs=4, max_minutes=300) == pytest.approx(300 * 60)
    assert mutation.share_seconds(10, jobs=4, max_minutes=None) is None


def test_a_command_past_its_time_is_stopped_and_one_inside_it_is_not():
    started = time.monotonic()
    slow = [sys.executable, "-c", "import time; time.sleep(60)"]
    assert mutation.run_for(slow, seconds=0.5) is False
    assert time.monotonic() - started < 30
    assert mutation.run_for([sys.executable, "-c", "pass"], seconds=60) is True
    assert mutation.run_for([sys.executable, "-c", "pass"], seconds=None) is True


def test_a_command_that_fails_is_an_error():
    with pytest.raises(subprocess.CalledProcessError):
        mutation.run_for([sys.executable, "-c", "raise SystemExit(3)"], seconds=60)


def test_one_broken_target_does_not_lose_the_others(tmp_path):
    def run(target, workdir, seconds):
        if target.name == "orders":
            raise subprocess.CalledProcessError(1, ["cosmic-ray", "baseline"])
        return _result(target)

    targets = [t for t in mutation.TARGETS if t.name in {"pnl", "orders", "halts"}]
    results = mutation.run_all(targets, tmp_path, jobs=2, seconds=60, run=run)
    assert [r["target"] for r in results] == [t.name for t in targets]
    broken = next(r for r in results if r["target"] == "orders")
    assert "baseline" in broken["error"]
    assert broken["survivors"] == []
    assert all("error" not in r for r in results if r["target"] != "orders")


def test_main_writes_the_summary_and_fails_when_a_target_broke(tmp_path, monkeypatch, capsys):
    out = tmp_path / "summary.json"

    def run(target, workdir, seconds):
        if target.name == "halts":
            raise subprocess.CalledProcessError(1, ["cosmic-ray", "baseline"])
        return _result(target, not_run=5)

    monkeypatch.setattr(mutation, "run_target", run)
    args = ["--only", "pnl,halts", "--summary", str(out), "--jobs", "2", "--max-minutes", "10"]
    assert mutation.main(args) == 1
    summary = json.loads(out.read_text(encoding="utf-8"))
    assert {t["target"] for t in summary["targets"]} == {"pnl", "halts"}
    assert "5 not run" in capsys.readouterr().out

    args[1] = "pnl"
    assert mutation.main(args) == 0


def test_main_still_fails_above_the_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(
        mutation, "run_target", lambda target, workdir, seconds: _result(target, 8, 2)
    )
    assert mutation.main(["--only", "pnl", "--summary", str(tmp_path / "s.json")]) == 1


def test_the_weekly_run_ends_before_its_job_limit():
    workflow = (ROOT / ".github" / "workflows" / "mutation.yml").read_text(encoding="utf-8")
    limit = re.search(r"timeout-minutes: (\d+)", workflow)
    budget = re.search(r'--max-minutes "\$\{MINUTES:-(\d+)\}"', workflow)
    assert limit is not None and budget is not None
    # Room for the install, the last mutants and the issue.
    assert int(budget.group(1)) + 20 <= int(limit.group(1))
