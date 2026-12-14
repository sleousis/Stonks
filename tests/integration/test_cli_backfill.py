"""``stonks ingest backfill``: refuses the free plan, needs migrated stores,
and reports progress from the state database. Hermetic: no key, no network."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from typer.testing import CliRunner

from stonks.cli import app
from stonks.ingest.backfill.state import BackfillState, UnitSpec
from stonks.store.state import SqliteState


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "default.toml").write_text(
        '[lake]\npath = "data/lake.duckdb"\n\n[state]\npath = "data/state.sqlite"\n'
    )
    monkeypatch.delenv("EODHD_API_KEY", raising=False)
    monkeypatch.delenv("STONKS_EODHD_PLAN", raising=False)
    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    return tmp_path


def test_run_refuses_the_free_plan(runner, cli_env):
    result = runner.invoke(app, ["ingest", "backfill", "run", "--until-budget"])
    assert result.exit_code == 2
    assert "STONKS_EODHD_PLAN" in result.output


def test_run_needs_a_key_on_the_paid_plan(runner, cli_env, monkeypatch):
    monkeypatch.setenv("STONKS_EODHD_PLAN", "all_in_one")
    result = runner.invoke(app, ["ingest", "backfill", "run", "--until-budget"])
    assert result.exit_code == 2
    assert "EODHD_API_KEY" in result.output


def test_status_asks_for_db_init_first(runner, cli_env):
    result = runner.invoke(app, ["ingest", "backfill", "status"])
    assert result.exit_code == 2
    assert "stonks db init" in result.output


def test_status_and_retry_read_the_state(runner, cli_env):
    with SqliteState(cli_env / "data" / "state.sqlite") as sqlite:
        sqlite.migrate()
        state = BackfillState(sqlite)
        state.add_units("daily", [UnitSpec("A.US", "US"), UnitSpec("B.US", "US")])
        unit = state.next_units("daily", 1)[0]
        state.mark_done(unit, calls=1, rows=5)
        other = state.next_units("daily", 1)[0]
        state.mark_failure(other, error="boom", calls=1, max_attempts=1, backoff=timedelta(0))
    result = runner.invoke(app, ["ingest", "backfill", "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    daily = next(p for p in payload["phases"] if p["phase"] == "daily")
    assert (daily["done"], daily["failed"], daily["remaining"]) == (1, 1, 0)
    assert payload["daily_budget"] == 95_000
    table = runner.invoke(app, ["ingest", "backfill", "status"])
    assert table.exit_code == 0
    assert "not listed yet" in table.output
    retried = runner.invoke(
        app, ["ingest", "backfill", "retry", "--phases", "daily", "--reason", "vendor fixed it"]
    )
    assert retried.exit_code == 0
    assert "1 failed units" in retried.output
    # REQ-DATA-GOV-3: a hand retry is audited with the actor and the reason
    with SqliteState(cli_env / "data" / "state.sqlite") as sqlite:
        [row] = sqlite.sql(
            "SELECT actor, target_kind, details_json FROM audit_log WHERE action = 'backfill.retry'"
        )
    assert row["actor"].startswith("cli") and row["target_kind"] == "backfill"
    details = json.loads(row["details_json"])
    assert details == {"phases": ["daily"], "units": 1, "reason": "vendor fixed it"}


def test_run_asks_for_db_init_when_the_reference_tables_are_missing(runner, cli_env, monkeypatch):
    import duckdb

    monkeypatch.setenv("STONKS_EODHD_PLAN", "all_in_one")
    monkeypatch.setenv("EODHD_API_KEY", "test-key")
    with SqliteState(cli_env / "data" / "state.sqlite") as sqlite:
        sqlite.migrate()
    # a lake from before migration 026: instruments but no reference tables
    con = duckdb.connect(str(cli_env / "data" / "lake.duckdb"))
    con.execute("CREATE TABLE instruments (id VARCHAR PRIMARY KEY)")
    con.close()
    result = runner.invoke(app, ["ingest", "backfill", "run", "--until-budget"])
    assert result.exit_code == 2, result.output
    assert "stonks db init" in result.output


# ---- start, pause, resume and status through the running app -----------------------------

_STATUS = {
    "state": "running",
    "running": True,
    "paused": False,
    "run_in_app": True,
    "request": {"phases": ["daily"], "exchanges": None, "budget": None},
    "phases": [
        {
            "phase": "daily",
            "title": "Daily bars",
            "listed": True,
            "done": 3,
            "failed": 0,
            "retry": 0,
            "remaining": 7,
            "calls": 3,
            "rows": 30,
            "calls_left": 7,
        }
    ],
    "today": {"day": "2026-12-05", "calls": 3, "vendor_used": None, "vendor_limit": None},
    "daily_budget": 95_000,
    "calls_left": 7,
    "eta_days": 0.0,
}


@pytest.fixture
def server(monkeypatch):
    """A fake running app: records each request and answers ``_STATUS``."""
    import httpx2

    import stonks.cli_backfill as cli_backfill
    from stonks.scheduling.api_client import SchedulerApiClient

    seen: list[tuple[str, str, bytes]] = []
    answer: dict = {"status": 200, "body": _STATUS}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append((request.method, request.url.path, request.content))
        return httpx2.Response(answer["status"], json=answer["body"])

    def client(url: str, token: str | None) -> SchedulerApiClient:
        return SchedulerApiClient(url, token=token, transport=httpx2.MockTransport(handler))

    monkeypatch.setattr(cli_backfill, "_client", client)
    monkeypatch.setenv("STONKS_API_TOKEN", "admin-token")
    return {"seen": seen, "answer": answer}


def test_start_asks_the_running_app(runner, cli_env, server):
    result = runner.invoke(
        app,
        [
            "ingest",
            "backfill",
            "start",
            "--phases",
            "daily,fx",
            "--budget",
            "50000",
            "--reason",
            "go",
        ],
    )
    assert result.exit_code == 0, result.output
    method, path, body = server["seen"][0]
    assert (method, path) == ("POST", "/api/ingest/backfill/start")
    assert json.loads(body) == {"phases": ["daily", "fx"], "budget": 50000, "reason": "go"}
    assert "running" in result.output


def test_pause_and_resume_ask_the_running_app(runner, cli_env, server):
    assert runner.invoke(app, ["ingest", "backfill", "pause", "--reason", "r"]).exit_code == 0
    assert runner.invoke(app, ["ingest", "backfill", "resume", "--reason", "r"]).exit_code == 0
    paths = [(m, p) for m, p, _ in server["seen"]]
    assert paths == [
        ("POST", "/api/ingest/backfill/pause"),
        ("POST", "/api/ingest/backfill/resume"),
    ]


def test_an_api_refusal_is_shown(runner, cli_env, server):
    server["answer"].update(
        status=409, body={"title": "Conflict", "detail": "set run_in_app = true"}
    )
    result = runner.invoke(app, ["ingest", "backfill", "start", "--reason", "r"])
    assert result.exit_code == 2
    assert "run_in_app" in result.output


def test_start_needs_the_token(runner, cli_env, server, monkeypatch):
    monkeypatch.delenv("STONKS_API_TOKEN")
    monkeypatch.delenv("STONKS_CLI_TOKEN", raising=False)
    result = runner.invoke(app, ["ingest", "backfill", "pause", "--reason", "r"])
    assert result.exit_code == 2
    assert "STONKS_CLI_TOKEN" in result.output


def test_status_with_a_server_reads_the_app(runner, cli_env, server):
    result = runner.invoke(
        app, ["ingest", "backfill", "status", "--json", "--server", "http://127.0.0.1:8001"]
    )
    assert result.exit_code == 0, result.output
    assert server["seen"][0][:2] == ("GET", "/api/ingest/backfill/status")
    assert json.loads(result.output)["state"] == "running"
    table = runner.invoke(
        app, ["ingest", "backfill", "status", "--server", "http://127.0.0.1:8001"]
    )
    assert table.exit_code == 0, table.output
    assert "running" in table.output


def test_status_without_a_server_reads_the_state_file(runner, cli_env, server, monkeypatch):
    monkeypatch.delenv("STONKS_API_URL", raising=False)
    with SqliteState(cli_env / "data" / "state.sqlite") as sqlite:
        sqlite.migrate()
    result = runner.invoke(app, ["ingest", "backfill", "status", "--json"])
    assert result.exit_code == 0, result.output
    assert server["seen"] == []


def test_every_control_needs_a_reason(runner, cli_env, server):
    """REQ-DATA-BF-14: nobody starts, pauses or retries without saying why."""
    for action in ("start", "pause", "resume", "retry"):
        result = runner.invoke(app, ["ingest", "backfill", action])
        assert result.exit_code == 2, action
    assert server["seen"] == []


def test_failed_lists_the_units_and_retry_is_audited(runner, cli_env):
    """REQ-DATA-BF-12 and REQ-DATA-BF-14 from the shell."""
    from datetime import timedelta

    state_path = cli_env / "data" / "state.sqlite"
    state_path.parent.mkdir(exist_ok=True)
    from stonks.ingest.backfill.state import BackfillState, UnitSpec
    from stonks.store.state import SqliteState

    with SqliteState(state_path) as sqlite:
        sqlite.migrate()
        state = BackfillState(sqlite)
        state.add_units("daily", [UnitSpec("AAA.US", "US")])
        (unit,) = state.next_units("daily", 5)
        state.mark_failure(unit, error="HTTP 500", calls=1, max_attempts=1, backoff=timedelta(0))
    listed = runner.invoke(app, ["ingest", "backfill", "failed"])
    assert listed.exit_code == 0, listed.output
    assert "AAA.US" in listed.output and "HTTP 500" in listed.output

    retried = runner.invoke(app, ["ingest", "backfill", "retry", "--reason", "vendor is back"])
    assert retried.exit_code == 0, retried.output
    assert "no failed units" in runner.invoke(app, ["ingest", "backfill", "failed"]).output
    with SqliteState(state_path) as sqlite:
        (row,) = sqlite.sql(
            "SELECT actor, details_json FROM audit_log WHERE action = 'backfill.retry'"
        )
    assert row["actor"].startswith("cli:")
    assert json.loads(row["details_json"])["reason"] == "vendor is back"
