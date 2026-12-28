"""The engine inside ``stonks serve`` (REQ-ADV-STREAM-13).

With ``[engine] run_in_app`` the app runs the engine on a thread: it reads
the lake through the app's own connection and writes every bar through the
``lake_write`` lane, so it works beside the app on the DuckDB bar table.
Hermetic: a recording played through the runner, the simulated broker."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pandas as pd
import pytest

from stonks.app.context import AppContext
from stonks.app.engine_host import EngineHostService
from stonks.app.errors import ConflictError
from stonks.app.stream_host import LAKE_WRITE_LANE
from stonks.config import Settings
from stonks.core.clock import FakeClock
from stonks.engine import control as control_mod
from stonks.engine.control import EngineControl
from stonks.engine.settings import EngineSettings, control_dir_for
from stonks.scheduling import jobs as jobs_mod
from tests.unit.engine.engine_fixtures import day_frame, record
from tests.unit.engine.minute_lake import DAYS, TICKERS, MinuteMomentum

DAY = DAYS[0]


def _first_hour() -> pd.DataFrame:
    """The session's first hour: enough bar closes to trade, fast to run."""
    frame = day_frame(DAY)
    stamps = pd.to_datetime(frame["timestamp"])
    return frame[stamps < stamps.min() + pd.Timedelta(minutes=60)]


class FakeLane:
    """Runs each write at once and counts it; ``busy`` refuses like a lane
    held by a long job."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, float | None]] = []
        self.busy = False

    def run_in_lane(self, lane: str, fn: Callable[[], Any], *, timeout: float | None = None) -> Any:
        if self.busy:
            raise ConflictError(f"the {lane} lane is busy with a running job")
        self.calls.append((lane, timeout))
        return fn()


@pytest.fixture
def app_ctx(tmp_path) -> Iterator[AppContext]:
    base = Settings()
    rec = record(_first_hour(), tmp_path / "rec")
    streaming = base.streaming.model_copy(
        update={
            "enabled": False,
            "source": "replay",
            "tickers": list(TICKERS),
            "backfill": False,
            "quality": False,
            "future_tolerance_seconds": None,
            "replay": base.streaming.replay.model_copy(update={"path": str(rec)}),
        }
    )
    engine = EngineSettings.model_validate(
        {
            "enabled": True,
            "run_in_app": True,
            "universe": list(TICKERS),
            "books": [{"id": "mm", "portfolio_id": "pf_default", "strategies": ["mm"]}],
        }
    )
    settings = base.model_copy(
        update={
            "lake": base.lake.model_copy(update={"path": tmp_path / "lake.duckdb"}),
            "state": base.state.model_copy(update={"path": tmp_path / "state.sqlite"}),
            "streaming": streaming,
            "engine": engine,
        }
    )
    ctx = AppContext(settings)
    ctx.start()
    with ctx.lake() as lake:
        for ticker in TICKERS:
            lake.con.execute(
                "INSERT INTO instruments (id, asset_class) VALUES (?, 'equity')", [ticker]
            )
    try:
        yield ctx
    finally:
        ctx.close()


def _host(ctx: AppContext, lane: FakeLane) -> EngineHostService:
    return EngineHostService(
        ctx,
        lane,
        clock=FakeClock(datetime(2026, 9, 24, 13, 0, tzinfo=UTC)),
        strategies=lambda: {"mm": MinuteMomentum({"lookback": 10})},
    )


def _control(ctx: AppContext) -> EngineControl:
    s = ctx.settings
    return EngineControl(control_dir_for(s.engine, s.state.path))


def test_the_app_runs_the_engine_and_writes_bars_through_the_lane(app_ctx) -> None:
    lane = FakeLane()
    host = _host(app_ctx, lane)
    control = _control(app_ctx)
    result = host.launch(control, DAY)
    assert result.command == ("stonks serve", "engine")
    assert host.wait(120), "the recording ends, so the engine stops"
    assert host.error is None
    stats = host.last_stats
    assert stats is not None and stats["orders_sent"] > 0, "the step saw the lane's bars"
    assert lane.calls and {name for name, _ in lane.calls} == {LAKE_WRITE_LANE}
    with app_ctx.lake() as lake:
        stored = lake.con.execute("SELECT count(*) FROM bars WHERE interval = '1m'").fetchone()
    assert stored is not None and stored[0] >= 2 * 58
    with app_ctx.state() as state:
        rows = state.sql("SELECT mode, status FROM engine_runs")
    assert [(r["mode"], r["status"]) for r in rows] == [("live", "stopped")]
    assert not control.running(), "the lock is released when the session ends"


def test_an_engine_write_never_waits_long_on_a_busy_lane(app_ctx) -> None:
    """A long ingest holding the lane must not stall every bar close: the
    engine's own writes wait a short time, then the runner's writer keeps
    the bars for its next flush."""
    lane = FakeLane()
    host = _host(app_ctx, lane)
    host.launch(_control(app_ctx), DAY)
    assert host.wait(120)
    waits = {t for _, t in lane.calls}
    assert waits and all(t is not None and t <= 5.0 for t in waits)


def test_a_second_start_is_refused_while_one_runs(app_ctx) -> None:
    control = _control(app_ctx)
    held = control.acquire()
    try:
        with pytest.raises(ConflictError, match="already runs"):
            _host(app_ctx, FakeLane()).launch(control, DAY)
    finally:
        held.release()


def test_an_engine_that_cannot_start_never_stops_the_app(app_ctx) -> None:
    app_ctx.settings.engine.books[0].strategies = ["no_such_strategy"]
    host = EngineHostService(
        app_ctx, FakeLane(), clock=FakeClock(datetime(2026, 9, 24, 13, 0, tzinfo=UTC))
    )
    control = _control(app_ctx)
    host.launch(control, DAY)
    assert host.wait(30)
    assert host.error is not None
    assert not control.running()
    host.stop_hosted()  # nothing left to stop, no error


def test_the_app_stop_ends_a_running_engine(app_ctx) -> None:
    host = _host(app_ctx, FakeLane())
    host.launch(_control(app_ctx), DAY)
    host.stop_hosted()
    assert not host.running()


def test_the_scheduler_and_console_start_it_in_the_app_when_hosted(app_ctx) -> None:
    host = _host(app_ctx, FakeLane())
    host.start_hosted()
    try:
        assert jobs_mod.engine_launcher() is host
    finally:
        host.stop_hosted()
    assert control_mod.hosted_launcher() is None
    assert isinstance(jobs_mod.engine_launcher(), control_mod.SubprocessLauncher)


def test_not_hosted_unless_run_in_app(app_ctx) -> None:
    app_ctx.settings.engine.run_in_app = False
    host = _host(app_ctx, FakeLane())
    host.start_hosted()
    assert control_mod.hosted_launcher() is None


def test_the_console_start_never_spawns_a_second_lake_writer(app_ctx) -> None:
    """``run_in_app`` on, but the app has not taken the engine on (a
    rehearsal, or the switch was turned on after the start): the console's
    start is refused, never a detached process."""
    from stonks.accounts import Scope
    from stonks.accounts.models import Role
    from stonks.app.engine_control import EngineControlRequest, EngineControlService

    service = EngineControlService(app_ctx, now=lambda: datetime(2026, 9, 24, 14, 0, tzinfo=UTC))
    with pytest.raises(ConflictError, match="runs inside the app"):
        service.start(
            Scope(user_id="usr_admin", role=Role.ADMIN),
            EngineControlRequest(reason="start the session"),
        )
    assert not _control(app_ctx).running()
    from stonks.engine.history import EngineHistory

    with app_ctx.state() as state:
        assert EngineHistory(state).list(limit=5) == [], "a refused start leaves no request row"
