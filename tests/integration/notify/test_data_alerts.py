"""REQ-DATA-INT-3: a data alert goes to the admins only. The owner's note
when their own orders were held is in ``test_tick_modes.py``."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import RawPriceBar
from stonks.notify import OutboxNotifier
from stonks.production.health import HealthCheck, HealthReport, notify_health_change
from stonks.scheduling.deadman import DeadlineWatchdog
from stonks.scheduling.jobs import JobSpec
from stonks.scheduling.runs import RunStore
from stonks.scheduling.triggers import SessionTrigger
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.conftest import FakeDataSource

from .fakes import FakeChannel


def _quarantine_breach(notifier, state_path, tmp_path) -> None:
    good = RawPriceBar(
        ticker="AAA.US",
        date=date(2025, 1, 2),
        open=10.0,
        high=11.0,
        low=9.0,
        close=10.0,
        adj_close=10.0,
        volume=5,
    )
    bad = good.model_copy(update={"date": date(2025, 1, 3), "high": 5.0})
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        source = FakeDataSource(prices={"AAA.US": [good, bad]})
        IngestPipeline(source, lake, notifier=notifier).run_prices(["AAA.US"])


def _failed_check(name: str):
    def run(notifier, state_path, tmp_path) -> None:
        report = HealthReport([HealthCheck(name, False, "late")], datetime.now(UTC))
        with SqliteState(state_path) as state:
            assert notify_health_change(report, notifier, state)

    return run


def _missed_job(notifier, state_path, tmp_path) -> None:
    store = RunStore(state_path)
    store.register_instance("i1", host="h", pid=1, now=datetime(2026, 9, 24, tzinfo=UTC))
    job = JobSpec(
        "ingest_prices",
        "ingest_prices",
        SessionTrigger("XNYS", offset=timedelta(minutes=30)),
        deadline=timedelta(minutes=60),
    )
    late = datetime(2026, 9, 25, 23, 0, tzinfo=UTC)
    assert DeadlineWatchdog([job], store, notifier).check(late)


@pytest.mark.parametrize(
    "produce",
    [
        pytest.param(_quarantine_breach, id="quarantine-breach"),
        pytest.param(_failed_check("freshness:AAA.US"), id="stale-prices"),
        pytest.param(_failed_check("backfill_stalled"), id="backfill-stalled"),
        pytest.param(_missed_job, id="missed-job"),
    ],
)
def test_a_data_alert_reaches_the_admins_and_no_trader(state, users, tmp_path, produce):
    notifier = OutboxNotifier(state.path, {"webhook": FakeChannel("webhook", default_enabled=True)})
    produce(notifier, state.path, tmp_path)
    for table in ("alerts", "notification_outbox"):
        told = {r["user_id"] for r in state.sql(f"SELECT user_id FROM {table}")}
        assert users["admin"].id in told, table
        assert not told & {users["alice"].id, users["bob"].id}, table
