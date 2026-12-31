"""The engine inside the app (REQ-LEAD-INTRA-2): it runs on the app's own
stream and its own copy of the lake, starts only with an intraday portfolio
and never takes the app down."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.accounts.models import DEFAULT_OWNER_ID
from stonks.app.context import AppContext
from stonks.app.engine_host import EngineHostService
from stonks.app.errors import ConflictError
from stonks.config import Settings
from stonks.core.clock import FakeClock
from stonks.core.interval import Interval
from stonks.core.stream import Heartbeat, StreamBar, TradeTick
from stonks.engine.control import EngineControl, SubprocessLauncher, hosted_launcher
from stonks.engine.recovery import EngineRuns
from stonks.engine.sessions import SessionRules
from stonks.engine.settings import control_dir_for
from stonks.engine.stored_books import StoredBook, StoredBooks
from stonks.scheduling.jobs import engine_launcher
from stonks.store import stream_bars
from stonks.streaming.feed import LiveFeed
from tests.unit.engine.minute_lake import DAYS, minute_frame
from tests.unit.streaming.test_feed import FakeRunner

DAY = DAYS[1]
OPEN = datetime(2026, 9, 25, 13, 30, tzinfo=UTC)
PRICE = 100.0


def until(check: Callable[[], object], seconds: float = 30.0) -> None:
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.005)


def minute_bar(n: int) -> StreamBar:
    at = OPEN + timedelta(minutes=n)
    return StreamBar(
        "AAA.US", at, Interval.MIN_1, PRICE, PRICE, PRICE, PRICE, 9, "fake", False, "venue"
    )


@pytest.fixture
def ctx(tmp_path) -> Iterator[AppContext]:
    settings = Settings()
    settings.lake.path = tmp_path / "lake.duckdb"
    settings.state.path = tmp_path / "state.sqlite"
    context = AppContext(settings)
    context.start()
    with context.lake() as lake:
        lake.con.execute("INSERT INTO instruments (id, asset_class) VALUES ('AAA.US', 'equity')")
        lake.upsert_bars(minute_frame(["AAA.US"], DAYS[:1]), interval=Interval.MIN_1)
    try:
        yield context
    finally:
        context.close()


@pytest.fixture
def portfolio(ctx) -> str:
    """Of the person who runs the install, the holder of its data key."""
    uid = DEFAULT_OWNER_ID
    with ctx.state() as state:
        pid = PortfolioRepository(state).create(Scope(user_id=uid, role=Role.ADMIN), name="Day").id
        StoredBooks(state).save(
            StoredBook(
                portfolio_id=pid,
                strategy_id="intraday_orb",
                tickers=("AAA.US",),
                sessions=SessionRules(entry_delay_minutes=5, flatten_at_close=True),
                loss_limit=0.02,
                close_at_limit=False,
                initial_cash=10_000.0,
                enabled=True,
                created_by=uid,
                created_at="2026-09-24T10:00:00+00:00",
                updated_at="2026-09-24T10:00:00+00:00",
            )
        )
    ctx.invalidate_settings()
    return pid


class Day:
    """One trading day played into the app's stream, minute by minute."""

    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        self.clock = FakeClock(OPEN - timedelta(minutes=15))
        self.runner, self.feed = FakeRunner(), LiveFeed()
        self.feed.attach(self.runner)  # type: ignore[arg-type]
        self.built: list = []
        self.host = EngineHostService(
            ctx, self.feed, clock=self.clock, on_built=self.built.append, bars_poll_seconds=0.05
        )
        self.control = EngineControl(control_dir_for(ctx.settings.engine, ctx.settings.state.path))

    def launch(self, day: date = DAY) -> None:
        self.host.launch(self.control, day)

    def started(self):
        until(lambda: self.built and self.built[0].started)
        return self.built[0]

    def minute(self, n: int, price: float) -> None:
        """Minute ``n`` of the session trades at ``price``, then closes."""
        process = self.built[0]
        for second in (1, 30, 59):
            at = OPEN + timedelta(minutes=n, seconds=second)
            self.clock.set(at)
            self._event(process, TradeTick("AAA.US", at, price, 100, "fake"))
        at = OPEN + timedelta(minutes=n + 1, seconds=5)
        self.clock.set(at)
        self._event(process, Heartbeat(at, "fake"))

    def _event(self, process, event) -> None:
        before = process.stats.events
        self.runner.event(event)
        until(lambda: process.stats.events > before)


@pytest.fixture
def day(ctx) -> Iterator[Day]:
    d = Day(ctx)
    yield d
    d.host.stop_hosted()


def rows(ctx, sql: str) -> list[dict]:
    with ctx.state() as state:
        return [dict(r) for r in state.sql(sql)]


def test_the_engine_trades_the_portfolio_on_the_app_s_stream(day, ctx, portfolio):
    day.launch()
    process = day.started()
    assert day.control.running() and process.mode == "live"
    # yesterday's minutes came with the copy, the app keeps its own lake
    assert len(process.lake.get_bars("AAA.US", Interval.MIN_1, datetime(2026, 9, 24), OPEN)) == 390
    for n in range(31):
        day.minute(n, PRICE)
    day.minute(31, PRICE * 1.01)  # above the range of the first half hour
    day.minute(32, PRICE * 1.01)
    day.minute(33, PRICE * 1.01)
    [order] = rows(ctx, "SELECT * FROM orders")
    assert (order["portfolio_id"], order["ticker"], order["side"]) == (portfolio, "AAA.US", "buy")
    assert order["strategy_owner"] == "intraday_orb"
    assert rows(ctx, "SELECT * FROM fills")
    with ctx.lake() as lake:  # the app's own stream stores the bars
        assert lake.get_bars(
            "AAA.US", Interval.MIN_1, datetime(2026, 9, 25), datetime(2026, 9, 26)
        ).empty
    day.host.stop_hosted()
    assert not day.host.running() and not day.control.running()
    [run] = rows(ctx, "SELECT * FROM engine_runs")
    assert run["status"] == "stopped" and run["session_date"] == "2026-09-25"
    assert day.host.error is None


def test_the_copy_holds_what_a_strategy_reads_and_never_trades(day, ctx, portfolio, monkeypatch):
    """A strategy may read the benchmark and the tickers it declares. They
    are in the engine's lake, not in what it trades or streams."""
    from stonks.strategies.examples.intraday_orb import OpeningRangeBreakout

    monkeypatch.setattr(
        OpeningRangeBreakout, "data_tickers", lambda self: ("REF.US",), raising=False
    )
    with ctx.lake() as lake:
        for ticker in ("SPY.US", "REF.US"):
            lake.upsert_bars(minute_frame([ticker], DAYS[:1]), interval=Interval.MIN_1)
    day.launch()
    process = day.started()
    since = datetime(2026, 9, 24)
    for ticker in ("SPY.US", "REF.US"):
        assert len(process.lake.get_bars(ticker, Interval.MIN_1, since, OPEN)) == 390
    assert process.universe == ["AAA.US"]


def test_a_streamed_minute_keeps_what_its_volume_covers(day, ctx, portfolio):
    """REQ-LEAD-LIVE-11: a strategy reads the usual full-market volume for
    the minutes of today, so the engine's lake says they are one venue's,
    wherever they came from."""
    day.runner.closed(minute_bar(0))  # closed before the engine started
    day.launch()
    process = day.started()
    day.minute(20, PRICE)
    day.runner.filled([minute_bar(10)])  # a gap filled during the day
    day.minute(21, PRICE)
    today = datetime(2026, 9, 25), datetime(2026, 9, 26)
    # the engine's thread may still read: a connection of our own
    con = process.lake.con.cursor()
    first = OPEN.replace(tzinfo=None)
    minutes = {first + timedelta(minutes=n) for n in (0, 10, 20, 21)}
    until(lambda: minutes <= set(stream_bars.coverage(con, "AAA.US", "1m", *today)))
    assert set(stream_bars.coverage(con, "AAA.US", "1m", *today).values()) == {"venue"}
    # yesterday's bars are the vendor's own
    before = datetime(2026, 9, 24), first - timedelta(minutes=1)
    assert stream_bars.coverage(con, "AAA.US", "1m", *before) == {}


def test_after_the_close_the_day_is_replayed(day, ctx, portfolio):
    day.launch()
    process = day.started()
    prices = [PRICE] * 31 + [PRICE * 1.01] * 4
    for n, price in enumerate(prices):
        day.minute(n, price)
    # the app's stream stored the same minutes
    frame = minute_frame(["AAA.US"], DAYS[1:]).head(len(prices))
    stored = frame.assign(open=prices, high=prices, low=prices, close=prices, adj_close=prices)
    with ctx.lake() as lake:
        lake.upsert_bars(stored.assign(volume=300), interval=Interval.MIN_1)
    close = OPEN + timedelta(minutes=390)
    day.clock.set(close + timedelta(minutes=11))
    day.runner.event(Heartbeat(day.clock.now(), "fake"))
    until(lambda: not day.host.running())
    assert process.stop_reason == "session over"
    [row] = rows(ctx, "SELECT * FROM intraday_sessions")
    assert (row["portfolio_id"], row["day"]) == (portfolio, "2026-09-25")
    assert (row["check_status"], row["check_json"]) == ("same", "[]")
    assert (row["orders"], row["filled_orders"], row["finished"]) == (1, 1, 0)


def test_a_day_the_app_missed_is_named(ctx, day):
    with ctx.state() as state:
        state.execute(
            "INSERT INTO intraday_sessions (portfolio_id, day, paper, finished, decisions, orders,"
            " filled_orders, check_status) VALUES ('p', '2026-09-24', 1, 1, 1, 0, 0, 'waiting')"
        )
    day.host.start_hosted()
    until(lambda: rows(ctx, "SELECT * FROM intraday_sessions")[0]["check_status"] != "waiting")
    [row] = rows(ctx, "SELECT * FROM intraday_sessions")
    assert row["check_status"] == "not_checked" and "not running" in row["check_json"]


def test_a_ticker_with_missing_minutes_is_not_opened(day, ctx, portfolio):
    day.launch()
    process = day.started()
    for n in range(31):
        day.minute(n, PRICE)
    day.runner.marks = frozenset({"AAA.US"})
    day.minute(31, PRICE * 1.01)
    day.minute(32, PRICE * 1.01)
    assert rows(ctx, "SELECT * FROM orders") == []
    assert process.stats.orders_gap_held >= 1
    day.runner.marks = frozenset()
    day.minute(33, PRICE * 1.01)
    day.minute(34, PRICE * 1.01)
    assert len(rows(ctx, "SELECT * FROM orders")) == 1


def test_a_stop_request_ends_the_run(day, ctx, portfolio):
    day.launch()
    day.started()
    day.control.request_stop("enough", actor="user:ada")
    day.runner.event(Heartbeat(day.clock.now(), "fake"))
    until(lambda: not day.host.running())
    assert day.control.wait_stopped(5)


def test_an_engine_that_cannot_start_leaves_the_app_running(day, ctx):
    day.launch()  # no intraday portfolio
    until(lambda: day.host.error is not None)
    until(lambda: not day.host.running())
    assert "intraday portfolio" in day.host.error
    assert not day.control.running()


def test_a_second_start_is_refused_while_one_runs(day, ctx, portfolio):
    day.launch()
    day.started()
    with pytest.raises(ConflictError, match="already runs"):
        day.launch()
    assert len(day.built) == 1


def test_a_start_is_refused_while_another_process_holds_the_engine(day, ctx, portfolio):
    held = day.control.acquire()
    try:
        with pytest.raises(ConflictError, match="already runs"):
            day.launch()
    finally:
        held.release()
    assert not day.host.running()


def test_not_hosted_unless_run_in_app(day, ctx, portfolio):
    """``[engine] run_in_app`` off: the engine is a process of its own, so
    the app neither takes the starts nor goes on with a session."""
    ctx.settings.engine.run_in_app = False
    day.host.start_hosted()
    assert hosted_launcher() is None
    earlier_run(ctx, day)
    day.clock.set(OPEN + timedelta(minutes=40))
    assert not day.host.resume()


def test_the_console_start_never_spawns_a_second_lake_writer(day, ctx, portfolio):
    """``run_in_app`` on, but the app has not taken the engine on (a
    rehearsal): the console's start is refused, never a detached process."""
    from stonks.app.engine_control import EngineControlRequest, EngineControlService
    from stonks.engine.history import EngineHistory

    service = EngineControlService(ctx, now=lambda: OPEN)
    with pytest.raises(ConflictError, match="runs inside the app"):
        service.start(
            Scope(user_id=DEFAULT_OWNER_ID, role=Role.ADMIN),
            EngineControlRequest(reason="start the session"),
        )
    assert not day.control.running()
    with ctx.state() as state:
        assert EngineHistory(state).list(limit=5) == [], "a refused start leaves no request row"


def earlier_run(ctx, day, *, stopped_by: str | None = None) -> str:
    """A run of today: one the app fell out of, or one ``stopped_by`` ended."""
    with ctx.state() as state:
        runs = EngineRuns(state, clock=day.clock)
        run_id = runs.start(DAY, "live", pid=1)
        if stopped_by is not None:
            runs.finish(run_id, "stopped", summary={"stopped_by": stopped_by})
    return run_id


@pytest.mark.parametrize("stopped_by", [None, "service:system"])
def test_a_session_the_app_fell_out_of_goes_on(day, ctx, portfolio, stopped_by):
    """A crash or a forced restart in the session must not leave what the
    portfolio holds without its exits until the next day."""
    first = earlier_run(ctx, day, stopped_by=stopped_by)
    day.clock.set(OPEN + timedelta(minutes=40))
    assert day.host.resume()
    day.started()
    ended, running = rows(ctx, "SELECT * FROM engine_runs ORDER BY rowid")
    assert ended["id"] == first and ended["status"] != "running"
    assert running["status"] == "running" and running["session_date"] == "2026-09-25"
    # The engine writes its start line just after it counts as started.
    asked = "SELECT * FROM engine_events WHERE kind = 'start'"
    until(lambda: rows(ctx, asked))
    [start] = rows(ctx, asked)
    assert start["actor"] == "service:system"


def test_only_an_interrupted_session_goes_on(day, ctx, portfolio):
    day.clock.set(OPEN + timedelta(minutes=40))
    assert not day.host.resume()  # nothing ran today: engine_start's own job
    earlier_run(ctx, day, stopped_by="user:ada")
    assert not day.host.resume()  # a person stopped it
    earlier_run(ctx, day)
    day.clock.set(OPEN + timedelta(minutes=390))
    assert not day.host.resume()  # the market is closed
    day.clock.set(OPEN + timedelta(minutes=40))
    ctx.settings.engine.enabled = False
    assert not day.host.resume()  # an admin switched it off
    assert day.built == [] and not day.host.running()


def test_the_start_of_the_app_asks_for_an_interrupted_session():
    from types import SimpleNamespace

    from stonks.app.drain_participants import engine

    asked = []
    host = SimpleNamespace(resume=lambda: asked.append(True))
    engine.build(SimpleNamespace(engine_host=host)).resume()
    assert asked == [True]


def test_the_app_takes_the_starts_over_and_gives_them_back(day):
    assert hosted_launcher() is None
    day.host.start_hosted()
    assert engine_launcher() is day.host
    day.host.stop_hosted()
    assert isinstance(engine_launcher(), SubprocessLauncher)
    with pytest.raises(ConflictError, match="stopping"):
        day.launch()
