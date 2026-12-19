"""CLI tests for ``stonks factors ranking`` (REQ-LEAD-RANK-1): save a
ranking system, list and show it, score a universe and delete it."""

from __future__ import annotations

import json

from stonks.cli import app
from tests.integration.test_cli_screener import AS_OF, runner, workdir  # noqa: F401

TREE = {
    "root": {
        "children": [
            {"factor": "$close / Ref($close, 20) - 1", "weight": 3},
            {
                "kind": "group",
                "name": "Cheap",
                "children": [{"factor": "$close", "direction": "lower"}],
            },
        ]
    }
}


def test_save_score_and_delete(runner, workdir, tmp_path):  # noqa: F811
    saved = runner.invoke(app, ["factors", "ranking", "save", "Trend", "--spec", json.dumps(TREE)])
    assert saved.exit_code == 0, saved.output
    rid = saved.output.split()[1]
    assert rid.startswith("rks_") and "2 factors" in saved.output
    assert rid in runner.invoke(app, ["factors", "ranking", "list"]).output
    shown = runner.invoke(app, ["factors", "ranking", "show", rid])
    assert shown.exit_code == 0 and "Cheap" in shown.output
    scored = runner.invoke(
        app,
        [
            "factors",
            "ranking",
            "scores",
            rid,
            "--as-of",
            AS_OF,
            "--tickers",
            "AAA.US,BBB.US,CCC.US",
        ],
    )
    assert scored.exit_code == 0, scored.output
    out = scored.output
    assert out.index("AAA.US") < out.index("BBB.US") < out.index("CCC.US")
    assert "100.0" in out
    path = tmp_path / "tree.json"
    path.write_text(json.dumps(TREE), encoding="utf-8")
    again = runner.invoke(app, ["factors", "ranking", "save", "Trend", "--file", str(path)])
    assert again.exit_code == 2 and "already" in again.output  # names are unique
    assert runner.invoke(app, ["factors", "ranking", "delete", rid]).exit_code == 0
    assert "no ranking systems" in runner.invoke(app, ["factors", "ranking", "list"]).output


def test_bad_trees_are_usage_errors(runner, workdir):  # noqa: F811
    assert runner.invoke(app, ["factors", "ranking", "save", "X"]).exit_code == 2
    assert runner.invoke(app, ["factors", "ranking", "save", "X", "--spec", "{"]).exit_code == 2
    bad = json.dumps({"root": {"children": [{"factor": "Ref($nope, 1)"}]}})
    assert runner.invoke(app, ["factors", "ranking", "save", "X", "--spec", bad]).exit_code == 2
    assert runner.invoke(app, ["factors", "ranking", "delete", "rks_missing"]).exit_code == 2


def test_rank_gap_shows_both_ways_and_counts_them(runner, workdir):  # noqa: F811
    args = ["factors", "rank-gap", "$close / Ref($close, 20) - 1", "--start", "2024-02-01"]
    args += ["--end", AS_OF, "--tickers", "AAA.US,BBB.US,CCC.US"]
    res = runner.invoke(app, [*args, "--top-pct", "0.3", "--sell-pct", "0.7"])
    assert res.exit_code == 0, res.output
    assert "without the gap" in res.output and "with the gap" in res.output
    assert "both ways counted as trials" in res.output
    quiet = runner.invoke(app, [*args, "--no-record"])
    assert quiet.exit_code == 0 and "trial ledger" not in quiet.output
    # the sell rank must be lower than the buy rank
    same = runner.invoke(app, [*args, "--top-pct", "0.3", "--sell-pct", "0.3"])
    assert same.exit_code == 2
