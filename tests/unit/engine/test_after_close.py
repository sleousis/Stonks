"""The check after the close, for both homes of the engine: a day a stop cut
off is replayed at the next start, and one that cannot be is named."""

from __future__ import annotations

import json
import threading
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest

from stonks.config import Settings
from stonks.core.clock import FakeClock
from stonks.engine import after_close
from stonks.engine.after_close import NO_BARS, TOO_LATE, AfterClose
from stonks.engine.session_log import SessionLog, log_path
from stonks.engine.settings import control_dir_for
from stonks.scheduling.jobs import build_job_specs
from stonks.scheduling.triggers import DailyTrigger
from tests.unit.engine.engine_fixtures import book, day_frame, record, replay_process
from tests.unit.engine.minute_lake import DAYS, MinuteMomentum, minute_lake

DAY = DAYS[0]
CLOSE = datetime(DAY.year, DAY.month, DAY.day, 20, tzinfo=UTC)


@pytest.fixture(scope="module")
def lake():
    lk = minute_lake()
    yield lk
    lk.close()


@pytest.fixture
def settings(tmp_path) -> Settings:
    settings = Settings()
    settings.state.path = tmp_path / "state.sqlite"
    return settings


@pytest.fixture
def traded(lake, state, settings, tmp_path, monkeypatch):
    """A day the engine traded and logged, not yet checked."""
    path = log_path(control_dir_for(settings.engine, settings.state.path), DAY)
    recording = record(day_frame(DAY), tmp_path / "rec")
    process = replay_process(lake, state, recording, [book("pf_default")])
    SessionLog(path).attach(process)
    process.run()
    monkeypatch.setattr(
        "stonks.engine.process.resolve_strategies",
        lambda *_a: {"0": MinuteMomentum({"lookback": 10})},
    )
    return path


def checker(settings, state, lake, at: datetime, **kw) -> AfterClose:
    return AfterClose(
        lambda: settings,
        state=lambda: nullcontext(state),
        lake=lambda: nullcontext(lake),
        clock=FakeClock(at),
        poll_seconds=0.0,
        **kw,
    )


def row(state) -> dict:
    [one] = state.sql("SELECT * FROM intraday_sessions")
    return dict(one)


def test_a_day_a_stop_cut_off_is_replayed_after_midnight(traded, lake, state, settings):
    checker(settings, state, lake, CLOSE + timedelta(hours=6)).left_over()
    assert row(state)["check_status"] == "same"


def test_a_day_is_not_checked_before_the_close(traded, lake, state, settings):
    checker(settings, state, lake, CLOSE - timedelta(minutes=1)).check(DAY)
    assert state.sql("SELECT * FROM intraday_sessions") == []


def test_the_final_bars_end_the_wait(traded, lake, state, settings, monkeypatch):
    """A stop leaves the day waiting. The next morning it is too late."""
    stopping = threading.Event()
    stopping.set()
    monkeypatch.setattr("stonks.engine.parity.bars_ready", lambda *_a: False)
    checker(settings, state, lake, CLOSE + timedelta(minutes=1), stopping=stopping).check(DAY)
    assert row(state)["check_status"] == "waiting"
    checker(settings, state, lake, CLOSE + timedelta(hours=9)).left_over()
    late = row(state)
    assert (late["check_status"], json.loads(late["check_json"])) == ("not_checked", [TOO_LATE])


def test_minutes_that_never_came_are_named(traded, lake, state, settings, monkeypatch):
    monkeypatch.setattr("stonks.engine.parity.bars_ready", lambda *_a: False)
    after = checker(settings, state, lake, CLOSE + timedelta(minutes=1), wait=timedelta(0))
    after.check(DAY)
    assert json.loads(row(state)["check_json"]) == [NO_BARS]


def test_the_replay_ends_before_the_vendor_s_final_bars(settings):
    """``stream_final`` puts the final bars in the recording's place."""
    [job] = [j for j in build_job_specs(settings.scheduler) if j.name == "stream_final"]
    assert isinstance(job.trigger, DailyTrigger)
    assert job.trigger.at > after_close.REPLAY_UNTIL
