"""A surviving mutant in a money path opens an issue (REQ-QUAL-TEST-6)."""

from __future__ import annotations

import json
from pathlib import Path

from tools import mutation, mutation_issue

ROOT = Path(__file__).resolve().parents[2]


def _summary(**survivors: list[dict]) -> dict:
    return {
        "gate_percent": 10.0,
        "surviving_percent": 4.0,
        "targets": [
            {
                "target": name,
                "module": next(t.module for t in mutation.TARGETS if t.name == name),
                "survived": len(found),
                "killed": 20,
                "survivors": found,
            }
            for name, found in survivors.items()
        ],
    }


SURVIVOR = {"file": "src/stonks/production/pnl.py", "line": 42, "operator": "core/NumberReplacer"}


def test_every_money_path_the_rule_names_has_a_target():
    areas = {t.area for t in mutation.TARGETS}
    assert set(mutation_issue.ISSUE_AREAS) <= areas


def test_every_target_names_files_that_exist():
    for target in mutation.TARGETS:
        assert (ROOT / target.module).exists(), target.name
        for test in target.tests:
            assert (ROOT / test).is_file(), (target.name, test)


def test_no_survivor_means_no_issue():
    assert mutation_issue.issue_body(_summary(pnl=[], halts=[])) is None


def test_a_survivor_in_pnl_opens_an_issue_naming_the_line():
    body = mutation_issue.issue_body(_summary(pnl=[SURVIVOR], orders=[]))
    assert body is not None
    assert "P&L" in body
    assert "src/stonks/production/pnl.py:42" in body
    assert "core/NumberReplacer" in body
    assert "REQ-QUAL-TEST-6" in body


def test_a_survivor_outside_the_named_paths_opens_none():
    # Fills and the ledger sync are guarded by the gate, not by an issue.
    fills = {"file": "src/stonks/backtest/fills.py", "line": 3, "operator": "x"}
    assert mutation_issue.issue_body(_summary(fills=[fills])) is None


def test_a_long_list_is_cut_so_github_accepts_the_issue():
    many = [SURVIVOR | {"line": n} for n in range(1, 2001)]
    names = [t.name for t in mutation.TARGETS if t.area in mutation_issue.ISSUE_AREAS]
    body = mutation_issue.issue_body(_summary(**dict.fromkeys(names, many)))
    assert body is not None
    assert len(body) < 60_000  # GitHub refuses a body past 65,536 characters
    assert "(2000 survived)" in body
    assert "more in the run's mutation-summary file" in body


def test_the_issue_says_how_many_mutants_the_run_did_not_reach():
    summary = _summary(pnl=[SURVIVOR])
    summary["targets"][0] |= {"mutants": 21, "not_run": 79}
    body = mutation_issue.issue_body(summary)
    assert body is not None
    assert "21 of 100 mutants tested this week" in body


def test_an_older_summary_without_areas_still_maps_by_target():
    summary = _summary(
        halts=[{"file": "src/stonks/production/halts.py", "line": 7, "operator": "y"}]
    )
    body = mutation_issue.issue_body(summary)
    assert body is not None
    assert "halts" in body


def test_main_writes_the_body_only_when_there_is_one(tmp_path):
    summary = tmp_path / "mutation-summary.json"
    out = tmp_path / "issue.md"
    summary.write_text(json.dumps(_summary(sizing=[SURVIVOR | {"file": "x.py"}])))
    assert mutation_issue.main([str(summary), "--out", str(out)]) == 0
    assert "sizing" in out.read_text(encoding="utf-8")
    out.unlink()
    summary.write_text(json.dumps(_summary(sizing=[])))
    assert mutation_issue.main([str(summary), "--out", str(out)]) == 0
    assert not out.exists()


def test_a_missing_summary_writes_nothing(tmp_path):
    out = tmp_path / "issue.md"
    assert mutation_issue.main([str(tmp_path / "none.json"), "--out", str(out)]) == 0
    assert not out.exists()


def test_the_weekly_workflow_files_the_issue():
    workflow = (ROOT / ".github" / "workflows" / "mutation.yml").read_text(encoding="utf-8")
    assert "issues: write" in workflow
    assert "python3 -m tools.mutation_issue" in workflow
    # A run by hand on a branch must not file an issue about main.
    assert "github.ref == 'refs/heads/main'" in workflow
    assert mutation_issue.TITLE in workflow
