"""The weekly ``ingest_funds`` scheduler job (REQ-BOOKS-LT-8): the holdings
list of every fund held in any portfolio, with a canned source."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time
from typing import Any

import pytest

from stonks.config import Settings
from stonks.funds.held import held_funds
from stonks.ingest.schemas import FundHoldingRow
from stonks.scheduling import local
from stonks.scheduling.api_backend import API_ACTIONS
from stonks.scheduling.config import SchedulerConfig
from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
from stonks.scheduling.jobs import JobSpec, RunContext, fund_lists_body
from stonks.scheduling.local import LOCAL_ACTIONS
from stonks.scheduling.triggers import DailyTrigger, Fire
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

AT = datetime(2026, 10, 17, 4, 30, tzinfo=UTC)


class FakeFunds:
    source_id = "fake"

    def __init__(self) -> None:
        self.asked: list[str] = []

    def fetch_fund_holdings(self, fund: str) -> list[FundHoldingRow]:
        self.asked.append(fund)
        return [
            FundHoldingRow(
                fund=fund, holding="AAPL.US", as_of=date(2026, 10, 15), weight=0.1, source="fake"
            )
        ]


def _settings(tmp_path, plan: str = "all_in_one") -> Settings:
    return Settings(
        lake={"path": tmp_path / "lake.duckdb"},
        state={"path": tmp_path / "state.sqlite"},
        notify={"backends": []},
        ensure={"plans": {"eodhd": plan}},
    )


def _seed(settings: Settings, *books: tuple[str, dict[str, float]]) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        lake.migrate()
        for ticker, kind in (("SPY.US", "etf"), ("AAPL.US", "common_stock"), ("VT.US", "ETF")):
            lake.con.execute(
                "INSERT INTO instruments (id, symbol, exchange, asset_class, security_type)"
                " VALUES (?, ?, 'US', 'equity', ?)",
                [ticker, ticker.split(".")[0], kind],
            )
    with SqliteState(settings.state.path) as state:
        state.migrate()
        owner = state.sql("SELECT id FROM users LIMIT 1")[0]["id"]
        for pid, held in books:
            state.execute(
                "INSERT INTO portfolios (id, owner_id, name, created_at, updated_at)"
                " VALUES (?, ?, ?, '2026-01-01', '2026-01-01')",
                [pid, owner, pid],
            )
            state.execute(
                "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json,"
                " total_value, portfolio_id) VALUES ('2026-10-16', '2026-10-16', 0, ?, 1, ?)",
                [json.dumps(held), pid],
            )


def _ctx(settings: Settings, params: dict[str, Any] | None = None) -> RunContext:
    return RunContext(
        spec=JobSpec(
            "ingest_funds", "ingest_funds", DailyTrigger(time(4, 30)), params=params or {}
        ),
        fire=Fire(AT, AT.date(), "k"),
        run_id="srun_t",
        now=AT,
        settings=settings,
        notifier=None,  # type: ignore[arg-type]
    )


def test_it_runs_weekly_on_every_backend():
    [job] = [j for j in SchedulerConfig().jobs if j.name == "ingest_funds"]
    assert job.enabled and job.trigger.weekdays == [5]  # type: ignore[union-attr]
    for registry in (LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS):
        assert "ingest_funds" in registry.names()


def test_every_held_fund_of_every_book_is_refreshed(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    _seed(
        settings,
        ("pf_a", {"SPY.US": 2.0, "AAPL.US": 1.0}),
        ("pf_b", {"SPY.US": 1.0, "VT.US": 3.0}),
        ("pf_c", {"SPY.US": 0.0}),
    )
    source = FakeFunds()
    monkeypatch.setattr(local, "build_source", lambda *_: source)
    out = LOCAL_ACTIONS.get("ingest_funds")(_ctx(settings))
    assert out.status == "succeeded", out.detail
    assert source.asked == ["SPY.US", "VT.US"]
    with DuckDBLake(settings.lake.path) as lake:
        stored = lake.sql("SELECT DISTINCT fund FROM fund_holdings ORDER BY fund")["fund"]
    assert list(stored) == ["SPY.US", "VT.US"]


def test_a_fund_the_lake_has_a_list_for_counts_without_a_type(tmp_path):
    settings = _settings(tmp_path)
    _seed(settings, ("pf_a", {"IWDA.AS": 1.0}))
    with DuckDBLake(settings.lake.path) as lake, SqliteState(settings.state.path) as state:
        assert held_funds(state, lake) == []
        lake.con.execute(
            "INSERT INTO fund_holdings (fund, holding, as_of, weight, source)"
            " VALUES ('IWDA.AS', 'AAPL.US', '2026-01-31', 0.05, 'fake')"
        )
        assert held_funds(state, lake) == ["IWDA.AS"]


def test_no_held_fund_is_a_skip(tmp_path):
    settings = _settings(tmp_path)
    _seed(settings, ("pf_a", {"AAPL.US": 1.0}))
    out = LOCAL_ACTIONS.get("ingest_funds")(_ctx(settings))
    assert (out.status, out.detail) == ("skipped", {"reason": "no_held_funds"})


@pytest.mark.parametrize("registry", [LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS])
def test_the_free_plan_has_no_lists_to_fetch(tmp_path, registry):
    out = registry.get("ingest_funds")(_ctx(_settings(tmp_path, plan="free")))
    assert (out.status, out.detail) == ("skipped", {"reason": "plan_has_no_fund_lists"})


def test_the_request_never_names_what_people_hold(tmp_path):
    assert fund_lists_body(_ctx(_settings(tmp_path))) == {"kind": "funds", "source": "eodhd"}
