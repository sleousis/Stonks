"""The daily ``ingest_fx`` job loads the rates the portfolios need
(REQ-BOOKS-FX-6)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time
from typing import Any

from stonks.config import Settings
from stonks.scheduling import local
from stonks.scheduling.api_backend import API_ACTIONS
from stonks.scheduling.config import SchedulerConfig
from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
from stonks.scheduling.jobs import JobSpec, RunContext, fx_body
from stonks.scheduling.local import LOCAL_ACTIONS
from stonks.scheduling.triggers import DailyTrigger, Fire
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.unit.test_fx_ingest import _FakeFx

AT = datetime(2026, 10, 16, 2, 30, tzinfo=UTC)


def _ctx(settings: Settings) -> RunContext:
    return RunContext(
        spec=JobSpec("ingest_fx", "ingest_fx", DailyTrigger(time(2, 30)), params={}),
        fire=Fire(AT, AT.date(), "k"),
        run_id="srun_t",
        now=AT,
        settings=settings,
        notifier=None,  # type: ignore[arg-type]
    )


def _seed(tmp_path, base: str, held: dict[str, float]) -> Settings:
    settings = Settings(
        lake={"path": tmp_path / "lake.duckdb"},
        state={"path": tmp_path / "state.sqlite"},
        notify={"backends": []},
    )
    with DuckDBLake(settings.lake.path) as lake:
        lake.migrate()
        lake.con.execute(
            "INSERT INTO instruments (id, exchange, asset_class, currency)"
            " VALUES ('SAP.XETRA', 'XETRA', 'equity', 'EUR')"
        )
    with SqliteState(settings.state.path) as state:
        state.migrate()
        owner = state.sql("SELECT id FROM users LIMIT 1")[0]["id"]
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, created_at, base_currency)"
            " VALUES ('pf_a', ?, 'A', 'simulated', '2026-01-01', ?)",
            [owner, base],
        )
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json,"
            " total_value, portfolio_id) VALUES ('2026-10-15', '2026-10-15', 0, ?, 1, 'pf_a')",
            [json.dumps(held)],
        )
    return settings


def test_it_runs_daily_on_every_backend():
    [job] = [j for j in SchedulerConfig().jobs if j.name == "ingest_fx"]
    assert job.enabled
    for registry in (LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS):
        assert "ingest_fx" in registry.names()


def test_the_needed_pair_is_loaded_without_being_named(tmp_path, monkeypatch):
    settings = _seed(tmp_path, "USD", {"SAP.XETRA": 3.0})
    source = _FakeFx({("EUR", "USD"): [(date(2026, 10, 15), 1.1)]})
    monkeypatch.setattr(local, "build_source", lambda *_: source)
    out = LOCAL_ACTIONS.get("ingest_fx")(_ctx(settings))
    assert out.status == "succeeded", out.detail
    with DuckDBLake(settings.lake.path) as lake:
        assert len(lake.get_fx_rates()) == 1
    # the request a person could read in the job list says no currency
    body: dict[str, Any] = fx_body(_ctx(settings))
    assert body == {"kind": "fx", "source": "eodhd"}


def test_nothing_to_convert_is_a_skip(tmp_path, monkeypatch):
    settings = _seed(tmp_path, "EUR", {"SAP.XETRA": 3.0})
    monkeypatch.setattr(local, "build_source", lambda *_: 1 / 0)
    out = LOCAL_ACTIONS.get("ingest_fx")(_ctx(settings))
    assert out.status == "skipped" and out.detail == {"reason": "no_pairs_needed"}
