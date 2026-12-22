"""The command line counts a rule strategy's checks and stops at its practice
end (REQ-FLOW-HONEST-7, -14): the last routes of ``test_fair_tests``."""

from __future__ import annotations

import json
from datetime import date

import pytest
from typer.testing import CliRunner

from stonks.cli import app
from stonks.store.state import SqliteState
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH
from stonks.strategies.rules.meaning import rule_inside
from tests.integration.test_cli_lab import FAST, UNIVERSE, WINDOW, lab_env  # noqa: F401
from tests.integration.test_rule_strategy_integration import TREND

pytestmark = pytest.mark.lockbox

PARAMS = json.dumps({"inner_class_path": RULE_STRATEGY_CLASS_PATH, "inner_params": {"spec": TREND}})
END = "2026-01-14"


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr("stonks.app.lab_lockbox._today", lambda: date(2027, 1, 15))


def _invoke(*args: str):
    return CliRunner().invoke(app, list(args), env={"COLUMNS": "250"})


def _looks(env) -> list[tuple[str, str]]:
    with SqliteState(env / "data" / "state.sqlite") as state:
        assert state.sql("SELECT COUNT(*) FROM flow_lineages")[0][0] == 1
        return [
            (r["kind"], r["window_end"]) for r in state.sql("SELECT * FROM flow_looks ORDER BY id")
        ]


def test_lab_run_stops_at_the_practice_end_and_counts(lab_env):  # noqa: F811
    args = ["trailing_stop", "--params", PARAMS, *UNIVERSE, *WINDOW, *FAST]
    r = _invoke("lab", "run", *args, "--tests", "deflated_sharpe")
    assert r.exit_code == 0, r.output
    assert f"The window ends on {END}, not 2026-04-01" in r.output
    assert "checks of this strategy so far: 1" in r.output
    assert "Too few trades to judge." in r.output or "It never traded" in r.output
    assert _looks(lab_env) == [("lab_run", END)]


def test_lab_run_can_still_open_the_lockbox(lab_env):  # noqa: F811
    args = ["trailing_stop", "--params", PARAMS, *UNIVERSE, *WINDOW, *FAST]
    r = _invoke("lab", "run", *args, "--tests", "oos", "--open-lockbox", "the final check")
    assert r.exit_code == 0, r.output
    assert _looks(lab_env) == [("lab_run", "2026-04-01")]


def test_lab_sweep_counts_each_rule_strategy_it_names(lab_env, monkeypatch):  # noqa: F811
    from stonks.app import sweep
    from stonks.lab import catalog
    from stonks.lab.lineage import LineageStore
    from stonks.strategies.rule_based import RuleStrategy

    classes = {RuleStrategy.id: RuleStrategy}
    for module in (catalog, sweep):
        monkeypatch.setattr(module, "strategy_catalog", lambda: classes)
    # the strategy was made before today's lockbox, so its practice end is earlier
    with SqliteState(lab_env / "data" / "state.sqlite") as state:
        state.migrate()
        store = LineageStore(state)
        meaning = rule_inside(RuleStrategy).meaning
        mine = store.start(store.owner(None), practice_end=date(2026, 1, 5))
        store.add_meaning(mine.id, meaning)
    args = ["--strategies", RuleStrategy.id, *UNIVERSE, "--start", "2025-10-01"]
    why = ["--hypothesis", "Winners keep winning for months", "--premortem", "Chop"]
    r = _invoke("lab", "sweep", *args, "--end", "2026-01-10", "--budget", "2", "--workers", "1",
                "--tests", "deflated_sharpe", *why)  # fmt: skip
    assert r.exit_code == 0 and "Error" not in r.output, r.output
    assert _looks(lab_env) == [("lab_run", "2026-01-05")]


def test_lab_ic_and_the_tear_sheet(lab_env, lake_trending):  # noqa: F811
    lake_trending.close()  # the command opens the file read-only
    r = _invoke(
        "lab", "ic", "--strategy", "trailing_stop", "--params", PARAMS, "--tickers",
        "UP.US,DOWN.US", "--workers", "1", "--horizons", "1",
    )  # fmt: skip
    assert r.exit_code == 0, r.output
    assert _looks(lab_env) == [("signal_ic", END)]
    out = lab_env / "sheet.html"
    r = _invoke(
        "report", "--backtest", "trailing_stop", "--params", PARAMS, "--tickers", "UP.US",
        *WINDOW, "--out", str(out),
    )  # fmt: skip
    assert r.exit_code == 0, r.output
    assert _looks(lab_env) == [("signal_ic", END), ("backtest", END)]
