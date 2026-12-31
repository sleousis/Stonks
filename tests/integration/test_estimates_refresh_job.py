"""The daily ``estimates_refresh`` scheduler job (REQ-LEAD-HIST-6): the
analyst estimates of the index stocks due this week, with a canned
source."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any

import pytest

from stonks.config import Settings
from stonks.ingest.metadata_bundle import CompanyData, MetadataBundle
from stonks.ingest.schemas import AnalystForecastRow
from stonks.ingest.sources.base import ApiUsage
from stonks.scheduling import local
from stonks.scheduling.api_backend import API_ACTIONS
from stonks.scheduling.config import SchedulerConfig
from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
from stonks.scheduling.jobs import JobSpec, RunContext
from stonks.scheduling.local import LOCAL_ACTIONS
from stonks.scheduling.triggers import DailyTrigger, Fire
from stonks.store.lake import DuckDBLake

AT = datetime(2026, 12, 18, 5, 30, tzinfo=UTC)


class FakeEstimates:
    source_id = "fake"
    serves_parts = frozenset({"profile"})
    in_hand = False

    def __init__(self) -> None:
        self.asked: list[tuple[str, tuple[str, ...]]] = []

    def fetch_usage(self) -> ApiUsage | None:
        return ApiUsage(used_today=1_000, daily_limit=100_000)

    def fetch_company_data(self, ticker: str, parts: Any) -> CompanyData:
        self.asked.append((ticker, tuple(parts)))
        row = AnalystForecastRow(
            ticker=ticker,
            period_end=date(2027, 12, 31),
            period_relative="current_year",
            eps_estimate_avg=2.5,
        )
        return CompanyData(metadata=MetadataBundle(analyst_forecasts=(row,)))


def _settings(tmp_path, plan: str = "all_in_one") -> Settings:
    return Settings(
        lake={"path": tmp_path / "lake.duckdb"},
        state={"path": tmp_path / "state.sqlite"},
        notify={"backends": []},
        ensure={"plans": {"eodhd": plan}},
    )


def _seed(settings: Settings) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        lake.migrate()
        stamp = datetime(2026, 1, 1)
        lake.con.execute(
            "INSERT INTO universe_definitions (id, kind, spec_json, created_at, updated_at)"
            " VALUES ('sp500', 'index', '{}', ?, ?)",
            [stamp, stamp],
        )
        for ticker in ("A.US", "B.US", "SPY.US"):
            lake.con.execute(
                "INSERT INTO universe_membership VALUES ('sp500', ?, '2010-01-01', NULL)", [ticker]
            )
        lake.con.execute(
            "INSERT INTO instruments (id, asset_class, security_type)"
            " VALUES ('SPY.US', 'equity', 'etf')"
        )


def _ctx(settings: Settings) -> RunContext:
    return RunContext(
        spec=JobSpec(
            "estimates_refresh",
            "estimates_refresh",
            DailyTrigger(time(5, 30)),
            params={"source": "eodhd"},
        ),
        fire=Fire(AT, AT.date(), "k"),
        run_id="srun_t",
        now=AT,
        settings=settings,
        notifier=None,  # type: ignore[arg-type]
    )


def test_it_runs_daily_on_every_backend():
    [job] = [j for j in SchedulerConfig().jobs if j.name == "estimates_refresh"]
    assert job.enabled and job.trigger.weekdays is None  # type: ignore[union-attr]
    for registry in (LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS):
        assert "estimates_refresh" in registry.names()


def test_the_index_stocks_get_a_stored_estimate_version(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    _seed(settings)
    source = FakeEstimates()
    monkeypatch.setattr(local, "build_source", lambda *_: source)
    out = LOCAL_ACTIONS.get("estimates_refresh")(_ctx(settings))
    assert out.status == "succeeded", out.detail
    assert source.asked == [("A.US", ("profile",)), ("B.US", ("profile",))]
    assert out.detail["plan"]["left_behind"] == 0
    with DuckDBLake(settings.lake.path) as lake:
        assert len(lake.get_analyst_forecast_versions("A.US")) == 1
        assert set(lake.estimate_refreshed_at(["A.US", "B.US"])) == {"A.US", "B.US"}
    # the next day nothing is due: a name is asked once a week
    source.asked.clear()
    out = LOCAL_ACTIONS.get("estimates_refresh")(_ctx(settings))
    assert source.asked == []
    assert out.detail["plan"]["due"] == 0


@pytest.mark.parametrize("registry", [LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS])
def test_the_free_plan_has_no_estimates(tmp_path, registry):
    out = registry.get("estimates_refresh")(_ctx(_settings(tmp_path, plan="free")))
    assert (out.status, out.detail) == ("skipped", {"reason": "plan_has_no_estimates"})
