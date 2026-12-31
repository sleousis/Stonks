"""The full backfill as a job inside the app (``stonks serve``): it runs on
its own thread, writes one batch at a time through the ``lake_write`` lane
so other lake writers are never starved, pauses and resumes, and comes
back after a restart as it was. A fake vendor, no network."""

from __future__ import annotations

import threading
from typing import Any

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.backfill_job import BackfillStartRequest
from stonks.app.context import AppContext
from stonks.app.drain import wait_until
from stonks.app.errors import ConfigurationError, ConflictError, ValidationError
from stonks.app.services import Services
from stonks.app.universes import LAKE_WRITE_LANE
from stonks.ingest.backfill.state import BackfillState
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.conftest import API_TOKEN, LOOPBACK
from tests.integration.test_backfill_runner import FakeVendor

PHASES = ["symbols", "daily"]
WAIT = 60.0


class BlockingVendor(FakeVendor):
    """Holds each daily fetch of ``blocked`` tickers until ``release`` is set."""

    def __init__(self, blocked: set[str] | None = None) -> None:
        super().__init__()
        self.blocked = blocked or set()
        self.release = threading.Event()
        self.waiting = threading.Event()

    def fetch_prices(self, ticker: str, since=None, until=None):  # type: ignore[override]
        if ticker in self.blocked:
            self.waiting.set()
            assert self.release.wait(WAIT), "the test never released the vendor"
        return super().fetch_prices(ticker, since, until)


@pytest.fixture(autouse=True)
def one_ticker_batches(monkeypatch):
    """One daily unit per batch, so a pause lands between batches."""
    from stonks.ingest.backfill.phases.daily import DailyPhase

    monkeypatch.setattr(DailyPhase, "batch_size", 1)


@pytest.fixture
def paid(settings):
    settings.ensure.plans["eodhd"] = "all_in_one"
    settings.ingest.backfill.run_in_app = True
    settings.ingest.backfill.requests_per_minute = 1000
    settings.ingest.backfill.network_threads = 1
    return settings


def _services(settings, vendor: FakeVendor) -> Services:
    svc = Services.create(AppContext(settings))
    svc.backfill.use_source(lambda: vendor)
    svc.start()
    return svc


def _summary(settings) -> dict[str, Any]:
    with SqliteState(settings.state.path) as sqlite:
        state = BackfillState(sqlite)
        return {"summary": state.summary(), "in_flight": state.in_flight("daily")}


def _bars(settings) -> int:
    with DuckDBLake(settings.lake.path) as lake:
        return int(lake.con.execute("SELECT COUNT(*) FROM bars").fetchone()[0])


# ---- off by default ---------------------------------------------------------------------


def test_off_by_default(settings):
    assert settings.ingest.backfill.run_in_app is False
    assert settings.ingest.backfill.auto_start is False
    svc = Services.create(AppContext(settings))
    svc.start()
    try:
        assert svc.backfill.status().state == "off"
        with pytest.raises(ConflictError, match="run_in_app"):
            svc.backfill.start(BackfillStartRequest(phases=PHASES))
        svc.backfill.start_hosted()  # nothing to start
        assert svc.backfill.status().running is False
    finally:
        svc.shutdown()


def test_start_refuses_the_free_plan_and_unknown_phases(paid):
    svc = _services(paid, FakeVendor())
    try:
        with pytest.raises(ValidationError, match="unknown backfill phases"):
            svc.backfill.start(BackfillStartRequest(phases=["nope"]))
        paid.ensure.plans["eodhd"] = "free"
        with pytest.raises(ConfigurationError, match="all_in_one"):
            svc.backfill.start(BackfillStartRequest(phases=PHASES))
    finally:
        svc.shutdown()


# ---- running -----------------------------------------------------------------------------


def test_a_run_fills_the_lake_and_reports_finished(paid):
    vendor = FakeVendor()
    svc = _services(paid, vendor)
    try:
        view = svc.backfill.start(BackfillStartRequest(phases=PHASES, budget=5000))
        assert view.running is True
        assert svc.backfill.wait(WAIT)
        status = svc.backfill.status()
    finally:
        svc.shutdown()
    assert status.state == "finished", status
    assert status.running is False
    assert status.last_stop == "finished"
    assert status.daily_budget == 5000
    daily = next(p for p in status.phases if p.phase == "daily")
    assert daily.done == 4 and daily.remaining == 0
    assert status.today.calls > 0
    assert _bars(paid) > 0


def test_start_twice_is_a_conflict(paid):
    vendor = BlockingVendor({"AAA.US"})
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        with pytest.raises(ConflictError, match="already running"):
            svc.backfill.start(BackfillStartRequest(phases=PHASES))
    finally:
        vendor.release.set()
        svc.shutdown()


def test_other_lake_writers_run_while_the_backfill_goes_on(paid):
    """Between write batches the lane is free: a short lake write queued on
    ``lake_write`` runs at once while the backfill is mid-run."""
    vendor = BlockingVendor({"BBB.US"})
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        assert svc.runner.run_in_lane(LAKE_WRITE_LANE, lambda: "written", timeout=5) == "written"
        assert svc.backfill.status().running is True
    finally:
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        svc.shutdown()


def test_backfill_writes_wait_for_a_busy_lane(paid):
    """A lake writer holding the lane holds the backfill's next write too."""
    vendor = BlockingVendor({"AAA.US"})
    svc = _services(paid, vendor)
    lane_busy = threading.Event()
    free_lane = threading.Event()

    def long_write() -> None:
        lane_busy.set()
        assert free_lane.wait(WAIT)

    holder = threading.Thread(
        target=lambda: svc.runner.run_in_lane(LAKE_WRITE_LANE, long_write, timeout=WAIT)
    )
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        done_before = _summary(paid)["summary"]["daily"].done
        holder.start()
        assert lane_busy.wait(WAIT)
        vendor.release.set()
        assert not svc.backfill.wait(1.0)  # its write waits for the lane
        assert _summary(paid)["summary"]["daily"].done == done_before
        free_lane.set()
        assert svc.backfill.wait(WAIT)
    finally:
        vendor.release.set()
        free_lane.set()
        holder.join(WAIT)
        svc.shutdown()
    assert svc.backfill.status().state == "finished"


def _hold_lane(svc) -> tuple[threading.Thread, threading.Event]:
    """Another lake writer holding ``lake_write`` until the event is set."""
    busy, free = threading.Event(), threading.Event()

    def long_write() -> None:
        busy.set()
        assert free.wait(WAIT)

    holder = threading.Thread(
        target=lambda: svc.runner.run_in_lane(LAKE_WRITE_LANE, long_write, timeout=WAIT)
    )
    holder.start()
    assert busy.wait(WAIT)
    return holder, free


def test_a_wait_for_a_busy_lane_beats_says_why_and_yields_to_a_pause(paid, monkeypatch):
    """Waiting for the lake writer is never silent (2026-12-08: "pausing"
    for hours): the wait beats ``alive_at``, ``detail`` says what it waits
    for, and a pause ends the run at once with nothing marked in flight."""
    import time

    from stonks.app import backfill_job

    monkeypatch.setattr(backfill_job, "_LANE_POLL_SECONDS", 0.02)
    svc = _services(paid, FakeVendor())
    holder, free = _hold_lane(svc)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        deadline = time.monotonic() + WAIT
        first = svc.backfill.status()
        while "lake writer" not in (first.detail or "") and time.monotonic() < deadline:
            time.sleep(0.02)
            first = svc.backfill.status()
        assert first.running is True
        assert "lake writer" in (first.detail or ""), first.detail
        assert first.progress is not None and first.progress.alive_at is not None
        time.sleep(0.2)
        later = svc.backfill.status()
        assert later.progress is not None and later.progress.alive_at is not None
        assert later.progress.alive_at > first.progress.alive_at

        svc.backfill.pause()
        assert svc.backfill.wait(5.0), "a pause must not wait for the busy lane"
        paused = svc.backfill.status()
        assert paused.state == "paused"
        assert _summary(paid)["in_flight"] == []
    finally:
        free.set()
        holder.join(WAIT)
        svc.shutdown()


def test_a_lane_that_stays_busy_ends_the_run_with_a_plain_reason(paid, monkeypatch):
    from stonks.app import backfill_job

    monkeypatch.setattr(backfill_job, "_LANE_POLL_SECONDS", 0.02)
    paid.ingest.backfill.lane_wait_minutes = 0.005  # 0.3 s
    svc = _services(paid, FakeVendor())
    holder, free = _hold_lane(svc)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert svc.backfill.wait(10.0), "a lane wait has a timeout"
        status = svc.backfill.status()
        assert status.state == "stopped"
        assert status.last_stop == "stopped"
        assert "lake writer" in (status.detail or "")
        assert _summary(paid)["in_flight"] == []
    finally:
        free.set()
        holder.join(WAIT)
        svc.shutdown()


def _topup_ready(paid, vendor: FakeVendor):
    """A lake with daily history, the clock three weekdays on: the next run
    has daily_topup units of two tickers each (one chunk per ticker)."""
    from datetime import UTC, datetime

    from tests.integration.test_backfill_runner import Clock

    clock = Clock(datetime(2026, 10, 12, 9, 0, tzinfo=UTC))
    clock.slept = []
    paid.ingest.backfill.write_chunk_tickers = 1
    svc = Services.create(AppContext(paid))
    svc.backfill.use_source(lambda: vendor, clock=clock, sleep=clock.sleep)
    svc.start()
    svc.backfill.start(BackfillStartRequest(phases=PHASES))
    assert svc.backfill.wait(WAIT)
    clock.now = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)  # Thursday
    return svc


def test_a_short_write_gets_in_during_a_long_bulk_day(paid, monkeypatch):
    """2026-12-10: a bulk day held lake_write for hours and every short
    write (universe create, index import) got 409 "lane is busy". Now the
    backfill gives way after the chunk in hand: the short write runs
    mid-unit, with nothing in flight, and the unit then goes on."""
    import time

    vendor = FakeVendor()
    svc = _topup_ready(paid, vendor)
    order: list[str] = []
    in_chunk, go_on = threading.Event(), threading.Event()
    upsert = DuckDBLake.upsert_prices

    def slow_upsert(self, frame, *args, **kwargs):
        if threading.current_thread().name == "stonks-backfill" and len(frame):
            tickers = sorted(set(frame["ticker"]))
            order.append(",".join(tickers))
            if not in_chunk.is_set():
                in_chunk.set()  # the backfill holds the lane, mid-unit
                assert go_on.wait(WAIT)
        return upsert(self, frame, *args, **kwargs)

    monkeypatch.setattr(DuckDBLake, "upsert_prices", slow_upsert)
    seen: dict[str, Any] = {}

    def short_write() -> str:
        order.append("short write")
        with SqliteState(paid.state.path) as sqlite:
            seen["in_flight"] = BackfillState(sqlite).in_flight("daily_topup")
        return "written"

    result: list[str] = []
    try:
        svc.backfill.start(BackfillStartRequest(phases=["daily_topup"]))
        assert in_chunk.wait(WAIT)
        writer = threading.Thread(
            target=lambda: result.append(
                svc.runner.run_in_lane(LAKE_WRITE_LANE, short_write, timeout=WAIT)
            )
        )
        writer.start()
        deadline = time.monotonic() + WAIT
        while svc.runner.lane_waiting(LAKE_WRITE_LANE) == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        go_on.set()
        writer.join(WAIT)
        assert result == ["written"]
        assert svc.backfill.wait(WAIT)
        status = svc.backfill.status()
    finally:
        go_on.set()
        svc.shutdown()
    # the short write ran between the first and second chunk of the day
    assert order[:3] == ["AAA.US", "short write", "BBB.US"], order
    assert seen["in_flight"] == []
    assert status.state == "finished", status
    topup = next(p for p in status.phases if p.phase == "daily_topup")
    assert topup.remaining == 0 and topup.failed == 0


def test_short_writes_in_a_row_never_stall_the_backfill(paid):
    """No deadlock and no livelock: short writes queued one after another
    on the lane each get in, and the backfill still stores a chunk per
    turn and finishes."""
    vendor = FakeVendor()
    svc = _topup_ready(paid, vendor)
    stop = threading.Event()
    count = [0]

    def keep_writing() -> None:
        while not stop.is_set():
            svc.runner.run_in_lane(
                LAKE_WRITE_LANE, lambda: count.__setitem__(0, count[0] + 1), timeout=WAIT
            )

    writers = [threading.Thread(target=keep_writing) for _ in range(2)]
    try:
        for w in writers:
            w.start()
        svc.backfill.start(BackfillStartRequest(phases=["daily_topup"]))
        assert svc.backfill.wait(WAIT), "the backfill must finish beside steady short writes"
        status = svc.backfill.status()
    finally:
        stop.set()
        for w in writers:
            w.join(WAIT)
        svc.shutdown()
    assert status.state == "finished", status
    assert count[0] > 0
    with SqliteState(paid.state.path) as sqlite:
        assert BackfillState(sqlite).in_flight("daily_topup") == []


# ---- pause and resume -----------------------------------------------------------------


def test_pause_stores_the_batch_in_flight_and_resume_finishes(paid):
    vendor = BlockingVendor({"AAA.US"})
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        view = svc.backfill.pause()
        assert view.state in ("pausing", "paused")
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        paused = svc.backfill.status()
        assert paused.state == "paused" and paused.paused is True
        seen = _summary(paid)
        assert seen["in_flight"] == []
        assert seen["summary"]["daily"].remaining > 0

        resumed = svc.backfill.resume()
        assert resumed.running is True
        assert svc.backfill.wait(WAIT)
        assert svc.backfill.status().state == "finished"
    finally:
        vendor.release.set()
        svc.shutdown()
    assert _summary(paid)["summary"]["daily"].remaining == 0


def test_pause_when_nothing_runs_is_a_conflict(paid):
    svc = _services(paid, FakeVendor())
    try:
        with pytest.raises(ConflictError, match="not running"):
            svc.backfill.pause()
    finally:
        svc.shutdown()


# ---- held for a backup or a restore (REQ-OPS-XC-14) -----------------------------------


def test_a_backup_holds_the_backfill_and_it_goes_on_after(paid):
    vendor = BlockingVendor({"AAA.US"})
    svc = _services(paid, vendor)
    try:
        assert svc.backfill in svc.backups._pause  # the wiring a backup uses
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        assert svc.backfill.hold("backup") is True
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        held = svc.backfill.status()
        assert held.running is False and held.state != "paused"
        assert _summary(paid)["in_flight"] == []

        svc.backfill.release("backup")
        assert wait_until(lambda: svc.backfill.status().state == "finished", WAIT)
    finally:
        vendor.release.set()
        svc.shutdown()
    assert _summary(paid)["summary"]["daily"].remaining == 0


def test_the_backfill_starts_again_only_when_the_last_holder_lets_go(paid):
    vendor = BlockingVendor({"AAA.US"})
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        assert svc.backfill.drain_stop() is True
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        # a backup while the app is drained: held by both
        assert svc.backfill.hold("backup") is True
        svc.backfill.release("backup")
        assert not wait_until(lambda: svc.backfill.running_thread(), 0.5)
        svc.backfill.drain_restart()
        assert wait_until(lambda: svc.backfill.status().state == "finished", WAIT)
    finally:
        vendor.release.set()
        svc.shutdown()


def test_a_backfill_that_was_not_running_is_left_alone(paid):
    svc = _services(paid, FakeVendor())
    try:
        assert svc.backfill.hold("restore") is False
        svc.backfill.release("restore")  # nothing to let go: no start
        assert svc.backfill.running_thread() is False
        assert svc.backfill.status().state == "idle"
    finally:
        svc.shutdown()


# ---- a run that ends by itself starts again --------------------------------------------


class FlakyVendor(FakeVendor):
    """Its first ``bad`` runs end with a database error."""

    def __init__(self, bad: int = 1) -> None:
        super().__init__()
        self.bad = bad
        self.runs = 0

    def set_request_meter(self, meter) -> None:  # type: ignore[override]
        if meter is not None:  # once per run, before anything is fetched
            self.runs += 1
            if self.runs <= self.bad:
                raise RuntimeError("the database is locked")
        super().set_request_meter(meter)


def _short_pauses(monkeypatch, first: float = 0.05) -> None:
    from stonks.app import backfill_job

    monkeypatch.setattr(backfill_job, "RESTART_FIRST_SECONDS", first)


def test_a_run_ended_by_an_error_starts_again_until_it_is_done(paid, monkeypatch):
    _short_pauses(monkeypatch)
    vendor = FlakyVendor(bad=3)
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert wait_until(lambda: svc.backfill.status().state == "finished", WAIT)
        assert svc.backfill.failure() is None
    finally:
        svc.shutdown()
    assert vendor.runs == 4
    assert _summary(paid)["summary"]["daily"].remaining == 0


def test_a_run_that_lost_the_lake_lane_starts_again(paid, monkeypatch):
    from stonks.app import backfill_job

    _short_pauses(monkeypatch)
    monkeypatch.setattr(backfill_job, "_LANE_POLL_SECONDS", 0.02)
    paid.ingest.backfill.lane_wait_minutes = 0.005  # 0.3 s
    svc = _services(paid, FakeVendor())
    holder, free = _hold_lane(svc)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert svc.backfill.wait(10.0)
        free.set()
        holder.join(WAIT)
        assert wait_until(lambda: svc.backfill.status().state == "finished", WAIT)
    finally:
        free.set()
        svc.shutdown()


def test_a_unit_longer_than_the_stop_timeout_does_not_lose_the_restart(paid, monkeypatch):
    from stonks.app import backfill_job

    monkeypatch.setattr(backfill_job, "STOP_TIMEOUT_SECONDS", 0.05)
    vendor = BlockingVendor({"AAA.US"})
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        assert svc.backfill.drain_stop() is True
        svc.backfill.drain_restart()
        # the unit takes many times the timeout, and only then ends
        assert not wait_until(lambda: not svc.backfill.running_thread(), 0.5)
        vendor.release.set()
        assert wait_until(lambda: svc.backfill.status().state == "finished", WAIT)
    finally:
        vendor.release.set()
        svc.shutdown()


def test_while_it_waits_to_start_again_it_says_so_and_can_be_paused(paid, monkeypatch):
    _short_pauses(monkeypatch, first=WAIT * 10)
    vendor = FlakyVendor()
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert svc.backfill.wait(WAIT)
        assert "starts again by itself at" in (svc.backfill.status().detail or "")
        assert "the database is locked" in (svc.backfill.failure() or "")
        [block] = [b for b in svc.degraded.blocks() if b.block == "backfill"]
        assert "starts again by itself at" in block.message

        assert svc.backfill.pause().state == "paused"
        assert svc.backfill.failure() is None
        svc.backfill.resume()  # a person does not wait for the pause to end
        assert wait_until(lambda: svc.backfill.status().state == "finished", WAIT)
    finally:
        svc.shutdown()


def test_a_backup_during_the_pause_holds_the_restart_back(paid, monkeypatch):
    _short_pauses(monkeypatch, first=0.3)
    svc = _services(paid, FlakyVendor())
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert svc.backfill.wait(WAIT)
        assert svc.backfill.hold("backup") is True
        assert not wait_until(lambda: svc.backfill.running_thread(), 0.8)
        svc.backfill.release("backup")
        assert wait_until(lambda: svc.backfill.status().state == "finished", WAIT)
    finally:
        svc.shutdown()


def test_nothing_starts_again_once_the_app_stops(paid, monkeypatch):
    _short_pauses(monkeypatch, first=0.3)
    vendor = FlakyVendor()
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert svc.backfill.wait(WAIT)
        svc.backfill.stop_hosted()
        assert not wait_until(lambda: svc.backfill.running_thread(), 0.8)
    finally:
        svc.shutdown()
    assert vendor.runs == 1


def test_a_setup_problem_waits_for_a_person(paid, monkeypatch):
    _short_pauses(monkeypatch)
    svc = _services(paid, FakeVendor())

    def refuse() -> FakeVendor:
        raise ConfigurationError("no key")

    svc.backfill.use_source(refuse)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert svc.backfill.wait(WAIT)
        assert not wait_until(lambda: svc.backfill.running_thread(), 0.5)
        assert "by itself" not in (svc.backfill.failure() or "")
    finally:
        svc.shutdown()


# ---- restarts --------------------------------------------------------------------------


def test_a_restart_resumes_a_run_that_was_going(paid):
    vendor = BlockingVendor({"AAA.US"})
    svc = _services(paid, vendor)
    svc.backfill.start(BackfillStartRequest(phases=PHASES))
    assert vendor.waiting.wait(WAIT)
    vendor.release.set()
    svc.shutdown()  # the app stops mid-run
    assert _summary(paid)["in_flight"] == []

    fresh = FakeVendor()
    svc = _services(paid, fresh)
    try:
        svc.backfill.start_hosted()
        assert svc.backfill.status().running is True or svc.backfill.wait(0)
        assert svc.backfill.wait(WAIT)
        assert svc.backfill.status().state == "finished"
    finally:
        svc.shutdown()
    assert _summary(paid)["summary"]["daily"].remaining == 0


def test_a_restart_keeps_a_paused_run_paused(paid):
    vendor = BlockingVendor({"AAA.US"})
    svc = _services(paid, vendor)
    svc.backfill.start(BackfillStartRequest(phases=PHASES))
    assert vendor.waiting.wait(WAIT)
    svc.backfill.pause()
    vendor.release.set()
    assert svc.backfill.wait(WAIT)
    svc.shutdown()

    paid.ingest.backfill.auto_start = True
    svc = _services(paid, FakeVendor())
    try:
        svc.backfill.start_hosted()
        status = svc.backfill.status()
        assert status.state == "paused" and status.running is False
    finally:
        svc.shutdown()


def test_auto_start_starts_on_boot(paid):
    paid.ingest.backfill.auto_start = True
    svc = _services(paid, FakeVendor())
    try:
        svc.backfill.start_hosted()
        status = svc.backfill.status()
        # every phase, in order: it runs until the app stops it
        assert status.state in ("running", "finished"), status
        assert status.request is not None and status.request.phases is None
    finally:
        svc.shutdown()
    assert svc.backfill.status().state in ("stopped", "finished")


# ---- the API ---------------------------------------------------------------------------


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {API_TOKEN}"}


def test_api_start_pause_resume_status(paid):
    vendor = BlockingVendor({"AAA.US"})
    svc = Services.create(AppContext(paid))
    svc.backfill.use_source(lambda: vendor)
    paid.api.allowed_hosts = ["testserver"]
    app = create_app(paid, services=svc, sse_poll_seconds=0.02)
    with TestClient(app, client=LOOPBACK) as tc:
        resp = tc.post(
            "/api/ingest/backfill/start", json={"phases": PHASES, "reason": "r"}, headers=_headers()
        )
        # REQ-API-JOBS-2: accepted, with where to follow it.
        assert resp.status_code == 202, resp.text
        assert resp.headers["Location"] == "/api/ingest/backfill/status"
        assert resp.json()["running"] is True
        assert vendor.waiting.wait(WAIT)
        again = tc.post("/api/ingest/backfill/start", json={"reason": "r"}, headers=_headers())
        assert again.status_code == 409

        resp = tc.post("/api/ingest/backfill/pause", json={"reason": "r"}, headers=_headers())
        assert resp.status_code == 200, resp.text
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        status = tc.get("/api/ingest/backfill/status", headers=_headers()).json()
        assert status["state"] == "paused" and status["paused"] is True
        assert {p["phase"] for p in status["phases"]} >= set(PHASES)
        assert {"today", "daily_budget", "calls_left", "eta_days"} <= set(status)

        resp = tc.post("/api/ingest/backfill/resume", json={"reason": "r"}, headers=_headers())
        assert resp.status_code == 200, resp.text
        assert svc.backfill.wait(WAIT)
        status = tc.get("/api/ingest/backfill/status", headers=_headers()).json()
        assert status["state"] == "finished"


def test_api_needs_an_admin(paid, monkeypatch):
    paid.api.allowed_hosts = ["testserver"]
    svc = Services.create(AppContext(paid))
    svc.backfill.use_source(FakeVendor)
    app = create_app(paid, services=svc)
    with TestClient(app, client=("203.0.113.7", 50000)) as tc:
        assert tc.get("/api/ingest/backfill/status").status_code == 401
        assert tc.post("/api/ingest/backfill/start", json={}).status_code == 401


def test_api_start_when_off_is_a_conflict(settings):
    settings.api.allowed_hosts = ["testserver"]
    app = create_app(settings)
    with TestClient(app, client=LOOPBACK) as tc:
        resp = tc.post("/api/ingest/backfill/start", json={"reason": "r"}, headers=_headers())
        assert resp.status_code == 409
        assert "run_in_app" in resp.text
        status = tc.get("/api/ingest/backfill/status", headers=_headers())
        assert status.status_code == 200
        assert status.json()["state"] == "off"


# ---- P49: startup and the status never stall on the state database -----------------------


def _block(monkeypatch, name: str) -> tuple[threading.Event, threading.Event]:
    """Make ``BackfillState.<name>`` wait until the test opens the gate."""
    entered, gate = threading.Event(), threading.Event()
    real = getattr(BackfillState, name)

    def blocked(self, *args, **kwargs):
        entered.set()
        gate.wait(WAIT)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(BackfillState, name, blocked)
    return entered, gate


def test_startup_serves_while_the_backfill_state_reads_are_blocked(paid, monkeypatch):
    import time

    paid.ingest.backfill.auto_start = True
    paid.api.allowed_hosts = ["testserver"]
    _, summary_gate = _block(monkeypatch, "summary")
    recovering, recover_gate = _block(monkeypatch, "recover_crashed")
    svc = Services.create(AppContext(paid))
    svc.backfill.use_source(FakeVendor)
    app = create_app(paid, services=svc)
    started = time.monotonic()
    try:
        with TestClient(app, client=LOOPBACK) as tc:
            # the lifespan finished while both reads were still blocked
            assert not summary_gate.is_set() and not recover_gate.is_set()
            assert time.monotonic() - started < WAIT / 2
            # crash recovery runs on the backfill's own thread
            assert recovering.wait(WAIT)
            assert tc.get("/api/health").status_code == 200
            for _ in range(5):
                asked = time.monotonic()
                resp = tc.get("/api/ingest/backfill/status", headers=_headers())
                assert time.monotonic() - asked < 10
                assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["state"] == "running"
            assert body["summary_age_seconds"] is None
            assert "being refreshed" in body["note"]
            refreshers = [
                t for t in threading.enumerate() if t.name.startswith("stonks-refresh-backfill")
            ]
            assert len(refreshers) == 1  # one refresh, however many polls
            summary_gate.set()
            recover_gate.set()
            deadline = time.monotonic() + WAIT
            while time.monotonic() < deadline:
                body = tc.get("/api/ingest/backfill/status", headers=_headers()).json()
                if body["note"] is None:
                    break
            assert body["note"] is None
            assert body["summary_age_seconds"] is not None
            assert {p["phase"] for p in body["phases"]}
    finally:
        summary_gate.set()
        recover_gate.set()


def test_status_serves_the_last_known_summary_when_a_read_is_slow(paid, monkeypatch):
    svc = _services(paid, FakeVendor())
    try:
        first = svc.backfill.status()
        assert first.note is None and first.phases
        _, gate = _block(monkeypatch, "summary")
        view = svc.backfill.status()
        assert view.phases == first.phases
        assert view.summary_age_seconds is not None
        assert "being refreshed" in (view.note or "")
        gate.set()
    finally:
        svc.shutdown()


def test_status_says_when_a_refresh_failed_and_old_counts_are_shown(paid, monkeypatch):
    svc = _services(paid, FakeVendor())
    try:
        first = svc.backfill.status()
        assert first.note is None and first.phases

        def broken(self):
            raise RuntimeError("database is locked")

        monkeypatch.setattr(BackfillState, "summary", broken)
        view = svc.backfill.status()
        assert view.phases == first.phases
        assert view.note is not None
        assert "could not be refreshed" in view.note and "database is locked" in view.note
    finally:
        svc.shutdown()


def test_a_scheduled_ingest_starts_between_backfill_batches(paid, monkeypatch):
    """REQ-DATA-BF-16: while the backfill runs, the daily ``ingest_prices``
    job queued on ``lake_write`` starts after the batch in hand, not after
    the whole run. The backfill holds its first write until the ingest job
    waits; the job then runs before the backfill's next batch, and its wait
    is the one batch, far under the 5 minute bar."""
    import time

    from stonks.app.ingest import IngestRequest
    from tests.integration.app.conftest import make_fake_source

    vendor = FakeVendor()
    ingest_source = make_fake_source()
    svc = Services.create(AppContext(paid, source_factory=lambda: ingest_source))
    svc.backfill.use_source(lambda: vendor)
    svc.start()
    order: list[str] = []
    in_batch, go_on = threading.Event(), threading.Event()
    upsert = DuckDBLake.upsert_prices

    def slow_upsert(self, frame, *args, **kwargs):
        if len(frame):
            if threading.current_thread().name == "stonks-backfill":
                order.append("backfill")
                if not in_batch.is_set():
                    in_batch.set()  # the backfill holds the lane, one batch in
                    assert go_on.wait(WAIT)
            else:
                order.append("ingest")
        return upsert(self, frame, *args, **kwargs)

    monkeypatch.setattr(DuckDBLake, "upsert_prices", slow_upsert)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert in_batch.wait(WAIT)
        job = svc.ingest.submit(IngestRequest(kind="prices", tickers=["NEW.US"]))
        deadline = time.monotonic() + WAIT
        while svc.runner.lane_waiting(LAKE_WRITE_LANE) == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        released = time.monotonic()
        go_on.set()
        done = svc.jobs.wait(job.id, timeout=WAIT)
        waited = time.monotonic() - released
        assert svc.backfill.wait(WAIT)
        status = svc.backfill.status()
    finally:
        go_on.set()
        svc.shutdown()
    assert done.status == "succeeded", done.error
    assert waited < 30.0  # one batch; the bar is 5 minutes
    # the ingest ran right after the batch in hand, before the next one
    assert order[:2] == ["backfill", "ingest"], order
    assert order.count("backfill") >= 2, order
    assert status.state == "finished", status


# ---- the refresh job --------------------------------------------------------------------


def test_the_refresh_job_starts_a_finished_backfill_again_and_nothing_else(paid):
    from datetime import date

    from stonks.scheduling.config import default_jobs
    from stonks.scheduling.in_process import InProcessExecutor
    from tests.integration.app.test_scheduling_backends import _ctx

    job = next(j for j in default_jobs() if j.name == "backfill_refresh")
    assert job.enabled is False
    vendor = BlockingVendor({"AAA.US"})
    svc = _services(paid, vendor)
    try:
        ex = InProcessExecutor(svc)

        def fire():
            ctx, _ = _ctx(paid, ex, "backfill_refresh", date(2026, 10, 15))
            out = ex.execute(ctx)
            return out.status, out.detail.get("reason") or out.detail.get("state")

        # a person starts the first fill
        assert fire() == ("skipped", "backfill_never_started")
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        assert fire() == ("skipped", "backfill_running")
        svc.backfill.pause()
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        assert fire() == ("skipped", "backfill_paused")
        svc.backfill.resume()
        assert svc.backfill.wait(WAIT)
        assert svc.backfill.status().state == "finished"
        assert fire()[0] == "succeeded"
        assert svc.backfill.wait(WAIT)
        status = svc.backfill.status()
        assert status.state == "finished"
        # the phases it was started with
        assert status.request is not None and status.request.phases == PHASES
    finally:
        vendor.release.set()
        svc.shutdown()
