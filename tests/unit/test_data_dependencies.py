"""When index membership, fundamentals and calendars last updated, and
which strategies, screens and universes read them (REQ-DATA-LOSS-7)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.ingest.data_dependencies import (
    DataAgeSettings,
    kinds_for_metrics,
    kinds_for_strategy,
    kinds_for_tables,
    last_updates,
    stale_kinds,
    updates_for,
)
from stonks.store.lake import DuckDBLake

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)


@pytest.fixture
def lake(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    yield lake
    lake.close()


def _run(lake: DuckDBLake, kind: str, finished: str, status: str = "ok") -> None:
    lake.con.execute(
        "INSERT INTO ingest_runs (source, kind, started_at, finished_at, status)"
        " VALUES ('eodhd', ?, ?, ?, ?)",
        [kind, finished, finished, status],
    )


def test_last_updates_read_the_newest_good_run_of_each_kind(lake):
    _run(lake, "fundamentals", "2026-11-01 08:00:00")
    _run(lake, "company:profile,statements", "2026-12-01 08:00:00", status="partial")
    _run(lake, "company:dividends", "2026-12-19 08:00:00")  # no statements
    _run(lake, "calendars", "2026-12-18 08:00:00")
    _run(lake, "calendars", "2026-12-19 08:00:00", status="error")
    _run(lake, "index_components", "2026-10-01 08:00:00")

    got = last_updates(lake)

    assert got["fundamentals"] == datetime(2026, 12, 1, 8, tzinfo=UTC)
    assert got["calendars"] == datetime(2026, 12, 18, 8, tzinfo=UTC)
    assert got["index_membership"] == datetime(2026, 10, 1, 8, tzinfo=UTC)


def test_an_imported_index_list_counts_as_an_index_update(lake):
    _run(lake, "index_components", "2026-10-01 08:00:00")
    lake.con.execute(
        "INSERT INTO index_constituent_snapshots VALUES ('sp500', DATE '2026-11-15', 'AAPL.US', 'csv')"
    )
    assert last_updates(lake)["index_membership"] == datetime(2026, 11, 15, tzinfo=UTC)


def test_a_lake_with_no_record_knows_no_date(lake):
    assert last_updates(lake) == {
        "index_membership": None,
        "fundamentals": None,
        "calendars": None,
    }


def test_a_lake_that_cannot_answer_knows_no_date():
    class Broken:
        def sql(self, *_a, **_k):
            raise RuntimeError("lake busy")

    assert last_updates(Broken()) == {
        "index_membership": None,
        "fundamentals": None,
        "calendars": None,
    }


def test_stale_kinds_pass_the_set_age_and_never_an_unknown_date():
    settings = DataAgeSettings(fundamentals_days=30, calendars_days=7, index_membership_days=10)
    updates = {
        "fundamentals": datetime(2026, 11, 1, tzinfo=UTC),  # 49 days
        "calendars": datetime(2026, 12, 15, tzinfo=UTC),  # 5 days
        "index_membership": None,
    }
    assert stale_kinds(updates, NOW, settings) == {"fundamentals"}
    assert stale_kinds(updates, NOW, settings.model_copy(update={"enabled": False})) == set()


def test_tables_map_to_the_data_they_come_from():
    assert kinds_for_tables(["income_statement", "earnings_calendar", "macro_indicators"]) == (
        "fundamentals",
        "calendars",
    )
    assert kinds_for_tables([]) == ()


def test_a_strategy_reads_fundamentals_from_its_declared_tables():
    qv = kinds_for_strategy("stonks.strategies.examples.quality_value:QualityValue", {})
    assert qv == ("fundamentals",)
    momentum = kinds_for_strategy("stonks.strategies.examples.momentum:Momentum", {})
    assert momentum == ()
    # an index universe adds index membership
    assert kinds_for_strategy(
        "stonks.strategies.examples.momentum:Momentum", {}, index_universe=True
    ) == ("index_membership",)


def test_an_unknown_or_user_strategy_reads_nothing_known():
    assert kinds_for_strategy("nowhere.at_all:Thing", {}) == ()
    assert kinds_for_strategy("stonks_user_strategies.mine:Mine", {}) == ()


def test_screen_metrics_of_the_fundamental_group_read_fundamentals():
    assert kinds_for_metrics(["pe_ratio"]) == ("fundamentals",)
    assert kinds_for_metrics(["return_3m"]) == ()
    assert kinds_for_metrics(["no_such_metric"]) == ()


def test_updates_for_name_the_date_age_and_staleness():
    settings = DataAgeSettings(fundamentals_days=30)
    updates = {
        "fundamentals": datetime(2026, 11, 1, tzinfo=UTC),
        "calendars": None,
        "index_membership": None,
    }
    got = updates_for(("fundamentals", "calendars"), updates, NOW, settings)
    assert [(u.kind, u.last_update_at, u.max_age_days, u.stale) for u in got] == [
        ("fundamentals", datetime(2026, 11, 1, tzinfo=UTC), 30, True),
        ("calendars", None, 14, False),
    ]


def test_settings_ship_in_the_default_config():
    from stonks.config import DEFAULT_CONFIG_PATH, load_settings

    shipped = load_settings(DEFAULT_CONFIG_PATH).production.data_age
    assert shipped.enabled is True
    assert shipped.max_days("fundamentals") == 120
    assert shipped.max_days("calendars") == 14
    assert shipped.max_days("index_membership") == 45


def test_describe_reads_the_lake_only_for_wanted_kinds(lake):
    from stonks.ingest.data_dependencies import describe

    _run(lake, "calendars", "2026-12-18 08:00:00")
    assert describe(lake, (), DataAgeSettings(), NOW) == []
    [got] = describe(lake, ("calendars",), DataAgeSettings(), NOW)
    assert got.model_dump(mode="json") == {
        "kind": "calendars",
        "last_update_at": "2026-12-18T08:00:00Z",
        "max_age_days": 14,
        "stale": False,
    }
