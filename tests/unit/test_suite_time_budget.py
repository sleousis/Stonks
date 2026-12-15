"""The default suite's time budget on the CI shards (REQ-QUAL-PERF-10)."""

from __future__ import annotations

import re
from pathlib import Path

from tools import suite_time_budget as budget

ROOT = Path(__file__).resolve().parents[2]


def test_a_shard_under_the_budget_passes():
    ok, message = budget.verdict(9 * 60, budget_seconds=15 * 60, label="shard 1 of 4")
    assert ok
    assert "shard 1 of 4" in message
    assert "9 min 0 s" in message


def test_a_shard_over_the_budget_fails_and_says_by_how_much():
    ok, message = budget.verdict(16 * 60 + 30, budget_seconds=15 * 60, label="shard 2 of 4")
    assert not ok
    assert "16 min 30 s" in message
    assert "15 min" in message


def test_the_budget_is_fifteen_minutes():
    assert budget.BUDGET_SECONDS == 15 * 60


def test_main_fails_past_the_budget_and_writes_the_summary(tmp_path):
    summary = tmp_path / "summary.md"
    code = budget.main(
        ["--started", "1000", "--now", "2000", "--label", "shard 3 of 4", "--summary", str(summary)]
    )
    assert code == 1
    assert "shard 3 of 4" in summary.read_text(encoding="utf-8")
    assert budget.main(["--started", "1000", "--now", "1500"]) == 0


def test_projected_shards_split_the_stored_seconds(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    for name in ("test_a.py", "test_b.py", "test_c.py"):
        (tests / name).write_text("x = 1\n", encoding="utf-8")
    durations = {"tests/test_a.py": 400.0, "tests/test_b.py": 300.0, "tests/test_c.py": 200.0}
    walls = budget.projected_shard_seconds(tmp_path, 2, durations=durations)
    # Longest first: a alone, b and c together, times the wall factor.
    assert walls == [
        400.0 * budget.WALL_PER_STORED_SECOND,
        500.0 * budget.WALL_PER_STORED_SECOND,
    ]


def test_the_stored_durations_fit_the_budget_on_the_ci_shards():
    """An early warning before CI: the measured seconds in
    tools/test_durations.json, split the way CI splits them, keep every
    shard of a full run under the budget."""
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    shards = int(re.search(r"^\s+CI_SHARDS:\s*(\d+)", workflow, re.MULTILINE).group(1))
    walls = budget.projected_shard_seconds(ROOT, shards)
    assert max(walls) < budget.BUDGET_SECONDS, [round(w) for w in walls]


def test_ci_runs_the_gate_on_every_full_shard():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "python3 -m tools.suite_time_budget" in workflow
