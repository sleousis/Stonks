"""A CLI write while the app holds the lake is one plain sentence and exit
code 3, never a DuckDB traceback (REQ-API-CLI-10)."""

from __future__ import annotations

import duckdb
import pytest

from stonks import cli
from stonks.store import lake as lake_mod
from stonks.store.lake import DuckDBLake, LakeLocked, is_lock_conflict

_HELD = (
    'IO Error: Could not set lock on file "lake.duckdb": Conflicting lock is held in '
    "python.exe (PID 4242)"
)


def _held(*_args, **_kwargs):
    raise duckdb.IOException(_HELD)


def test_a_held_lake_raises_lake_locked(tmp_path, monkeypatch):
    monkeypatch.setattr(lake_mod.duckdb, "connect", _held)
    with pytest.raises(LakeLocked) as caught:
        DuckDBLake(tmp_path / "lake.duckdb")
    assert "running app" in str(caught.value)


def test_other_io_errors_are_not_lock_conflicts():
    assert is_lock_conflict(duckdb.IOException(_HELD))
    assert not is_lock_conflict(duckdb.IOException("IO Error: disk full"))


def test_the_cli_prints_one_sentence_and_exits_busy(monkeypatch, capsys):
    def run() -> None:
        raise LakeLocked(__import__("pathlib").Path("lake.duckdb"))

    monkeypatch.setattr(cli, "app", run)
    with pytest.raises(SystemExit) as code:
        cli.main()
    assert code.value.code == 3
    out = capsys.readouterr().out
    assert "running app" in out and "Traceback" not in out


def test_a_raw_duckdb_lock_error_is_caught_too(monkeypatch, capsys):
    monkeypatch.setattr(cli, "app", _held)
    with pytest.raises(SystemExit) as code:
        cli.main()
    assert code.value.code == 3
    assert "--server" in capsys.readouterr().out


def _workspace(tmp_path, monkeypatch) -> None:
    from stonks.config import LakeConfig, Settings, StateConfig

    settings = Settings(
        lake=LakeConfig(path=tmp_path / "lake.duckdb"),
        state=StateConfig(path=tmp_path / "state.sqlite"),
    )
    monkeypatch.setattr(cli, "_settings", lambda: settings)
    monkeypatch.setattr(cli, "_build_source", lambda *_a: None)
    monkeypatch.delenv("STONKS_API_URL", raising=False)


class _App:
    """A fake running app: records what the CLI sent it."""

    def __init__(self) -> None:
        self.posts: list[tuple[str, dict]] = []

    def __call__(self, url, token=None, **_kw):
        self.token = token
        return self

    def post(self, path, body):
        self.posts.append((path, body))
        return {"id": "job_42", "status": "queued"}

    def close(self) -> None:
        pass


def test_ingest_prices_hands_the_work_to_the_app_while_it_holds_the_lake(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from stonks.scheduling import api_client

    fake = _App()
    monkeypatch.setattr(lake_mod.duckdb, "connect", _held)
    monkeypatch.setattr(api_client, "SchedulerApiClient", fake)
    monkeypatch.setenv("STONKS_CLI_TOKEN", "stk_a_b")
    _workspace(tmp_path, monkeypatch)
    r = CliRunner().invoke(
        cli.app,
        ["ingest", "prices", "--tickers", "AAPL.US", "--since", "2026-01-02", "--source", "yahoo"],
    )
    assert r.exit_code == 0, r.output
    assert fake.posts == [
        (
            "/api/ingest/runs",
            {
                "kind": "prices",
                "source": "yahoo",
                "tickers": ["AAPL.US"],
                "since": "2026-01-02",
                "reason": "none given (typed at the shell)",
            },
        )
    ]
    assert fake.token == "stk_a_b"
    assert "job_42" in r.output


def test_tick_hands_the_work_to_the_app_while_it_holds_the_lake(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from stonks.scheduling import api_client

    fake = _App()
    monkeypatch.setattr(lake_mod.duckdb, "connect", _held)
    monkeypatch.setattr(api_client, "SchedulerApiClient", fake)
    monkeypatch.setenv("STONKS_CLI_TOKEN", "stk_a_b")
    _workspace(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "_require_config", lambda: None)
    r = CliRunner().invoke(cli.app, ["tick", "--dry-run", "--tickers", "AAPL.US"])
    assert r.exit_code == 0, r.output
    path, body = fake.posts[0]
    assert path == "/api/ticks"
    assert body["reason"] and body["dry_run"] is True and body["tickers"] == ["AAPL.US"]


def test_without_a_token_the_cli_says_how_to_send_it_through_the_app(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    monkeypatch.setattr(lake_mod.duckdb, "connect", _held)
    monkeypatch.delenv("STONKS_CLI_TOKEN", raising=False)
    monkeypatch.delenv("STONKS_API_TOKEN", raising=False)
    _workspace(tmp_path, monkeypatch)
    r = CliRunner().invoke(cli.app, ["ingest", "prices", "--tickers", "AAPL.US"])
    assert r.exit_code == 2
    assert "STONKS_CLI_TOKEN" in r.output
