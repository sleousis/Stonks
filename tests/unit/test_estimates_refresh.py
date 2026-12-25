"""The weekly refresh of analyst estimates (REQ-LEAD-HIST-6).

Common stocks in stored index universes get their estimates refreshed at
least once a week, oldest first, and never past the share of the daily
vendor budget the refresh may use."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from stonks.ingest.estimates_refresh import (
    EstimatesRefreshSettings,
    calls_allowed,
    due_for_refresh,
    index_stocks,
    plan_estimates_refresh,
)
from stonks.ingest.sources.base import ApiUsage
from stonks.store.lake import DuckDBLake

NOW = datetime(2026, 12, 18, 7, 0)
DAY = NOW.date()


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    db.con.execute(
        "INSERT INTO universe_definitions (id, kind, spec_json, created_at, updated_at) VALUES"
        " ('sp500', 'index', '{}', ?, ?), ('mine', 'list', '{}', ?, ?)",
        [NOW, NOW, NOW, NOW],
    )
    rows = [
        ("sp500", "A.US", date(2010, 1, 1), None),
        ("sp500", "B.US", date(2010, 1, 1), None),
        ("sp500", "SPY.US", date(2010, 1, 1), None),
        ("sp500", "GONE.US", date(2010, 1, 1), date(2020, 1, 1)),
        ("mine", "LIST.US", date(2010, 1, 1), None),
    ]
    db.con.executemany("INSERT INTO universe_membership VALUES (?, ?, ?, ?)", rows)
    db.con.executemany(
        "INSERT INTO instruments (id, asset_class, security_type) VALUES (?, ?, ?)",
        [
            ("A.US", "equity", "common_stock"),
            ("B.US", "equity", None),
            ("SPY.US", "equity", "etf"),
            ("LIST.US", "equity", "common_stock"),
        ],
    )
    yield db
    db.close()


def test_only_common_stocks_of_index_universes_today(lake):
    # an ETF, a name that left the index and a list universe are left out;
    # a stock without a stored type counts
    assert index_stocks(lake, DAY) == ["A.US", "B.US"]


def test_never_refreshed_first_then_the_oldest(lake):
    lake.record_estimate_refreshes(["A.US"], NOW - timedelta(days=8))
    lake.record_estimate_refreshes(["C.US"], NOW - timedelta(days=9))
    lake.record_estimate_refreshes(["D.US"], NOW - timedelta(days=2))
    names = ["A.US", "B.US", "C.US", "D.US"]
    seen = lake.estimate_refreshed_at(names)
    assert due_for_refresh(seen, NOW, every_days=7, tickers=names) == ["B.US", "C.US", "A.US"]


def test_a_daily_run_keeps_every_name_within_a_week(lake):
    # refreshed at 07:05 a week ago, the run at 07:00 must still take it
    lake.record_estimate_refreshes(["A.US"], NOW - timedelta(days=7) + timedelta(minutes=5))
    seen = lake.estimate_refreshed_at(["A.US"])
    assert due_for_refresh(seen, NOW, every_days=7) == ["A.US"]


def test_calls_stay_inside_the_share_of_the_daily_budget():
    settings = EstimatesRefreshSettings(max_calls_per_day=2_000, keep_free_share=0.2)
    assert calls_allowed(settings, None) == 2_000
    # 100,000 a day with 20,000 kept free for other work
    usage = ApiUsage(used_today=95_000, daily_limit=100_000)
    assert calls_allowed(settings, usage) == 0
    usage = ApiUsage(used_today=79_500, daily_limit=100_000)
    assert calls_allowed(settings, usage) == 500


def test_the_plan_takes_whole_tickers_within_the_calls(lake):
    settings = EstimatesRefreshSettings(max_calls_per_day=15, calls_per_ticker=10)
    plan = plan_estimates_refresh(lake, NOW, settings, usage=None)
    assert plan.tickers == ["A.US"]
    assert plan.due == 2
    assert plan.left_behind == 1
    assert plan.calls == 10


def test_a_refresh_is_recorded_per_ticker(lake):
    lake.record_estimate_refreshes(["A.US"], NOW - timedelta(days=8))
    lake.record_estimate_refreshes(["A.US"], NOW)
    assert lake.estimate_refreshed_at(["A.US", "B.US"]) == {"A.US": NOW}


def test_first_estimate_day_shows_on_the_data_page(lake):
    from stonks.app.market_history import history_coverage

    lake.upsert_analyst_forecasts(
        __import__("pandas").DataFrame(
            [
                {
                    "ticker": "A.US",
                    "period_end": date(2027, 12, 31),
                    "period_relative": "current_year",
                    "eps_estimate_avg": 2.0,
                }
            ]
        ),
        known_at=datetime(2026, 12, 1, 9),
    )
    view = history_coverage(lake)
    assert view.first_estimate_day == date(2026, 12, 1)


class _Source:
    def __init__(self, usage: ApiUsage | None = None) -> None:
        self.usage = usage

    def fetch_usage(self) -> ApiUsage | None:
        return self.usage


class _Pipeline:
    def __init__(self, failed: tuple[str, ...] = ()) -> None:
        self.asked: list[tuple[list[str], tuple[str, ...]]] = []
        self.failed = failed

    def run_company_data(self, tickers, parts):
        from stonks.ingest.pipeline import IngestRunResult

        self.asked.append((list(tickers), tuple(parts)))
        return IngestRunResult(
            run_id=1,
            kind="company:profile",
            status="partial" if self.failed else "ok",
            tickers_ok=len(tickers) - len(self.failed),
            tickers_failed=len(self.failed),
            failed=self.failed,
        )


def test_a_run_asks_for_the_plan_and_records_what_loaded(lake):
    from stonks.ingest.estimates_refresh import run_estimates_refresh

    pipeline = _Pipeline(failed=("B.US",))
    result, plan = run_estimates_refresh(
        pipeline, _Source(), lake, EstimatesRefreshSettings(), now=NOW
    )
    # one fundamentals call a name, the profile part carries the estimates
    assert pipeline.asked == [(["A.US", "B.US"], ("profile",))]
    assert plan is not None and plan.due == 2
    # the failed name stays due, so the next run asks again
    assert lake.estimate_refreshed_at(["A.US", "B.US"]) == {"A.US": NOW}
    assert result.tickers_failed == 1


def test_a_spent_budget_asks_for_nothing(lake):
    from stonks.ingest.estimates_refresh import run_estimates_refresh

    pipeline = _Pipeline()
    spent = _Source(ApiUsage(used_today=90_000, daily_limit=100_000))
    _, plan = run_estimates_refresh(pipeline, spent, lake, EstimatesRefreshSettings(), now=NOW)
    assert plan is not None and plan.tickers == [] and plan.left_behind == 2
    assert pipeline.asked == [([], ("profile",))]


def test_the_job_skips_on_the_free_plan():
    from stonks.config import Settings
    from stonks.scheduling.jobs import estimates_body

    class Ctx:
        params: dict = {"source": "eodhd"}
        settings = Settings()

    ctx = Ctx()
    ctx.settings.ensure.plans["eodhd"] = "free"
    assert estimates_body(ctx) is None  # type: ignore[arg-type]
    ctx.settings.ensure.plans["eodhd"] = "all_in_one"
    assert estimates_body(ctx) == {"kind": "estimates", "source": "eodhd"}  # type: ignore[arg-type]
