"""The monthly ``sample_check`` scheduler action (REQ-LEAD-HIST-13): it
skips while off on every backend and until a month has passed, and the
local backend draws the sample, stores both match rates and alerts the
admins when a half is under its gate."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.config import Settings
from stonks.ingest.schemas import RawPriceBar
from stonks.production.sample_check import latest_sample_check
from stonks.scheduling.api_backend import API_ACTIONS
from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
from stonks.scheduling.jobs import JobSpec, RunContext
from stonks.scheduling.local import LOCAL_ACTIONS
from stonks.scheduling.triggers import DailyTrigger, Fire
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.test_sample_check_lake import fill_lake

AT = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)


class Notes:
    def __init__(self):
        self.sent = []

    def notify(self, notification):
        self.sent.append(notification)


def _settings(tmp_path, enabled=True, **extra) -> Settings:
    return Settings(
        state={"path": tmp_path / "state.sqlite"},
        lake={"path": tmp_path / "lake.duckdb"},
        notify={"backends": []},
        production={"sample_check": {"enabled": enabled, **extra}},
    )


def _ctx(settings, notifier=None, now=AT) -> RunContext:
    return RunContext(
        spec=JobSpec("sample_check", "sample_check", DailyTrigger(at=AT.time())),
        fire=Fire(now, now.date(), "k"),
        run_id="srun_t",
        now=now,
        settings=settings,
        notifier=notifier,  # type: ignore[arg-type]
    )


class Canned:
    """A second price source that returns the lake's own bars."""

    source_id = "canned"

    def __init__(self, frames):
        self.frames = frames

    def fetch_prices(self, ticker, since=None, until=None):
        f = self.frames[ticker]
        return [
            RawPriceBar(ticker=ticker, date=d, open=1.0, high=1.0, low=1.0, close=c,
                        adj_close=a, volume=1)
            for d, c, a in zip(f["date"], f["close"], f["adj_close"], strict=True)
            if since <= d <= until
        ]  # fmt: skip


@pytest.fixture
def filled(tmp_path, monkeypatch):
    settings = _settings(tmp_path, prices=30, statements=30)
    with SqliteState(settings.state.path) as state:
        state.migrate()
    db = DuckDBLake(settings.lake.path)
    try:
        frames = fill_lake(db)
    finally:
        db.close()
    monkeypatch.setattr(
        "stonks.ingest.sources.registry.build_source", lambda sid, cfg: Canned(frames)
    )
    return settings


@pytest.mark.parametrize("registry", [LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS])
def test_the_job_skips_while_off(tmp_path, registry):
    out = registry.get("sample_check")(_ctx(_settings(tmp_path, enabled=False)))
    assert out.status == "skipped" and out.detail["reason"] == "disabled"


def test_the_local_job_stores_both_rates_and_alerts_below_the_gate(filled):
    notes = Notes()
    out = LOCAL_ACTIONS.get("sample_check")(_ctx(filled, notes))
    assert out.status == "succeeded" and out.alerted
    # the prices all match, one of the three statement values is 3% off
    assert out.detail["price_match_rate"] == 1.0
    assert out.detail["statement_match_rate"] == pytest.approx(2 / 3)
    [note] = notes.sent
    assert "statements" in note.message and "97%" in note.message
    with SqliteState(filled.state.path) as state:
        row = latest_sample_check(state)
    assert row is not None and row["alert"] is True and row["source"] == "canned"
    assert row["statement_match_rate"] == pytest.approx(2 / 3)

    # a week later the month has not passed: nothing runs and nothing is sent
    again = LOCAL_ACTIONS.get("sample_check")(_ctx(filled, notes, now=AT + timedelta(days=7)))
    assert again.status == "skipped" and again.detail["reason"] == "not_due"
    assert len(notes.sent) == 1


def test_a_clean_run_is_stored_without_an_alert(filled, monkeypatch):
    # every statement value matches once the gate is lowered under 2 in 3
    settings = filled.model_copy(
        update={
            "production": filled.production.model_copy(
                update={
                    "sample_check": filled.production.sample_check.model_copy(
                        update={"min_statement_rate": 0.5}
                    )
                }
            )
        }
    )
    notes = Notes()
    out = LOCAL_ACTIONS.get("sample_check")(_ctx(settings, notes))
    assert out.status == "succeeded" and not out.alerted and notes.sent == []


def test_the_service_runs_now_and_reads_the_latest(filled):
    from stonks.app.context import AppContext
    from stonks.app.sample_checks import SampleCheckService

    context = AppContext(filled)
    try:
        service = SampleCheckService(context)
        assert service.latest() is None
        view = service.run(now=AT)
        assert view.ran and view.check is not None and view.check.alert
        latest = service.latest()
        assert latest is not None and latest.id == view.check.id
        assert latest.statements.match_rate == pytest.approx(2 / 3)
        assert latest.ran_at.date() == date(2026, 12, 6)
    finally:
        context.close()
