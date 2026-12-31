"""``stonks plans``: the same actions as the API and MCP (REQ-LEAD-EASE-3)."""

from __future__ import annotations

import json
import math
from datetime import date

import pytest
from typer.testing import CliRunner

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.app.plans import PlanService
from stonks.cli import app
from stonks.cli_plans import parse_mix
from stonks.store.state import SqliteState
from tests.fixtures.plan_world import PlanWorld

START, END = date(2025, 1, 2), date(2025, 12, 19)
WHO = ["--user", "ann@example.com"]


@pytest.fixture
def cli(tmp_path, monkeypatch):
    """A data folder with prices, one person and one portfolio."""
    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("COLUMNS", "300")
    closes = {
        "AAA.US": lambda i: 40.0 + 4 * math.sin(i / 9),
        "BIG.US": lambda i: 900.0,
    }
    PlanWorld(tmp_path, closes, START, END)
    with SqliteState(tmp_path / "state.sqlite") as state:
        ann = UserRepository(state).create(
            display_name="Ann", role=Role.TRADER, actor="t", email="ann@example.com"
        )
        pid = PortfolioRepository(state).create(Scope.for_user(ann), name="Cli").id
    runner = CliRunner()

    def run(*args: str, ok: bool = True) -> str:
        out = runner.invoke(app, ["plans", *args, *WHO])
        assert (out.exit_code == 0) is ok, out.output
        return out.stdout if ok else out.output

    return run, pid


def _new(pid: str, *more: str) -> list[str]:
    return [
        "create", "--portfolio", pid, "--amount", "300", "--currency", "usd",
        "--first", "2025-01-02", "--mix", "AAA.US=60,BIG.US=40", *more,
    ]  # fmt: skip


def test_the_whole_life_of_a_plan(cli):
    run, pid = cli
    shown = run(*_new(pid, "--preview"))
    assert "BIG.US" in shown and "months of saving" in shown
    assert "no plans" in run("list")
    made = run(*_new(pid, "--name", "Two"))
    plan_id = made.split()[0]
    assert "reminds you" in made and "300.00 USD monthly" in made
    [listed] = json.loads(run("list", "--json"))
    assert listed["id"] == plan_id and listed["terms"]["acts"] == "remind"

    assert "350.00 USD" in run("change", plan_id, "--amount", "350", "--band", "8")
    now = json.loads(run("show", plan_id, "--json"))
    assert now["terms"]["drift_band"] == pytest.approx(0.08)
    assert now["terms"]["target"]["weights"] == {"AAA.US": 0.6, "BIG.US": 0.4}
    assert "paused" in run("pause", plan_id)
    assert "active" in run("resume", plan_id)
    assert "skipped by you" in run("skip", plan_id)
    replay = json.loads(
        run("replay", plan_id, "--start", "2025-01-01", "--end", "2025-12-01", "--json")
    )
    assert replay["dates"] == 11 and replay["plan"]["deposited"] == 350.0 * 11
    assert "ended" in run("end", plan_id, "--yes")
    run("change", plan_id, "--amount", "10", ok=False)
    assert run("dates", plan_id)


def test_bad_options_are_said_in_one_sentence(cli):
    run, pid = cli
    assert "TICKER=percent" in run(*_new(pid)[:-1], "AAA.US", ok=False)
    run("show", "pln_nope", ok=False)
    run("change", "pln_nope", ok=False)


def test_a_change_that_needs_a_second_factor_waits_as_a_draft(cli, monkeypatch):
    from stonks.auth.errors import StepUpRequired

    run, pid = cli
    plan_id = run(*_new(pid)).split()[0].rstrip(":")

    def refuse(self, *args, **kwargs):
        raise StepUpRequired("needs a fresh second factor")

    monkeypatch.setattr(PlanService, "change", refuse)
    said = run("change", plan_id, "--amount", "900")
    assert "second factor" in said and "web app" in said
    now = json.loads(run("show", plan_id, "--json"))
    assert now["terms"]["amount"] == 300.0
    [draft] = now["drafts"]
    assert (draft["action"], draft["terms"]["amount"]) == ("change", 900.0)


def test_run_works_every_due_date(cli):
    _, _pid = cli
    out = CliRunner().invoke(app, ["plans", "run"])
    assert out.exit_code == 0 and "plans 0" in out.output


def test_a_mix_is_typed_in_percent():
    assert parse_mix("vwce.xetra=80, EUNA.XETRA=20%") == {"VWCE.XETRA": 0.8, "EUNA.XETRA": 0.2}
