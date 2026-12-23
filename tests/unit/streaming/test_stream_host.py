"""Real-time prices inside the app (REQ-LEAD-LIVE-1, REQ-LEAD-LIVE-2): on by
default, turned off by one switch without a restart, and end-of-day prices
said once when the key has no live stream."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import Role, UserRepository
from stonks.app.context import AppContext
from stonks.app.stream_host import StreamHostService
from stonks.config import Settings
from stonks.core.clock import FakeClock
from stonks.core.stream import Heartbeat, TradeTick
from stonks.streaming.base import StreamAuthError, StreamConfigError, StreamingSource
from stonks.streaming.runner import StreamRunner
from tests.unit.streaming.test_lane import FakeLane
from tests.unit.streaming.test_symbols import watch

#: A Monday, 11:00 in New York.
NOW = datetime(2026, 9, 28, 15, 0, tzinfo=UTC)


class LiveSource(StreamingSource):
    """Streams nothing but heartbeats until it is closed, and what a test
    hands it."""

    source_id = "fake"

    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail
        self.closed = threading.Event()
        self.asked: list[list[str]] = []
        self.changed: list[list[str]] = []
        self.queue: list = []

    @classmethod
    def from_settings(cls, ctx):
        return cls()

    def stream(self, tickers):
        self.asked.append(list(tickers))
        if self.fail is not None:
            raise self.fail
        while not self.closed.is_set():
            yield self.queue.pop(0) if self.queue else Heartbeat(NOW, "fake")
            time.sleep(0.002)

    def supports(self, ticker: str) -> bool:
        return ticker.endswith(".US")

    def resubscribe(self, tickers) -> bool:
        self.changed.append(list(tickers))
        return True

    def close(self) -> None:
        self.closed.set()


def until(check: Callable[[], object], seconds: float = 15.0) -> None:
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.005)


@pytest.fixture
def ctx(tmp_path) -> Iterator[AppContext]:
    settings = Settings()
    settings.lake.path = tmp_path / "lake.duckdb"
    settings.state.path = tmp_path / "state.sqlite"
    context = AppContext(settings)
    context.start()
    try:
        yield context
    finally:
        context.close()


@pytest.fixture
def ada(ctx) -> str:
    with ctx.state() as state:
        uid = (
            UserRepository(state)
            .create(display_name="Ada", role=Role.ADMIN, actor="t", email="ada@x.io")
            .id
        )
        watch(state, uid, ["A.US", "OTHER.XX"])
    return uid


class Hosted:
    def __init__(self, ctx: AppContext, *, fail: Exception | None = None) -> None:
        self.sources: list[LiveSource] = []
        self.clock = FakeClock(NOW)
        self.fail = fail

        def build() -> StreamRunner:
            if isinstance(self.fail, StreamConfigError):
                raise self.fail
            source = LiveSource(self.fail)
            self.sources.append(source)
            return StreamRunner(source, ctx.settings.streaming, clock=self.clock)

        self.host = StreamHostService(ctx, FakeLane(), build=build, clock=self.clock)


@pytest.fixture
def hosted(ctx) -> Iterator[Hosted]:
    h = Hosted(ctx)
    yield h
    h.host.stop_hosted()


def notices(ctx) -> list[dict]:
    with ctx.state() as state:
        rows = state.sql("SELECT * FROM notification_outbox WHERE dedupe_key LIKE 'live-prices:%'")
        return [dict(r) for r in rows]


def test_live_prices_are_on_by_default_and_run_in_the_app():
    settings = Settings()
    assert settings.streaming.enabled and settings.streaming.run_in_app


def test_the_stream_starts_with_the_symbols_it_picked(hosted, ada):
    hosted.host.start_hosted()
    until(lambda: hosted.sources and hosted.sources[0].asked)
    assert hosted.sources[0].asked == [["A.US"]]
    assert hosted.host.state == "live"


def test_a_new_watchlist_entry_streams_on_the_open_connection(hosted, ada, ctx):
    hosted.host.check()
    until(lambda: hosted.sources[0].asked)
    with ctx.state() as state:
        state.execute("""UPDATE watchlists SET tickers_json = '["A.US", "B.US"]'""")
    hosted.host.check()
    until(lambda: hosted.sources[0].changed)
    assert hosted.sources[0].changed == [["A.US", "B.US"]]
    assert len(hosted.sources) == 1 and len(hosted.sources[0].asked) == 1


def test_nothing_to_stream_starts_no_stream(hosted, ctx):
    hosted.host.check()
    assert hosted.host.state == "no_symbols" and not hosted.host.running()


def test_the_admin_s_switch_works_without_a_restart(hosted, ada, ctx):
    hosted.host.check()
    until(lambda: hosted.host.running())
    ctx.settings.streaming.enabled = False
    hosted.host.check()
    assert not hosted.host.running() and hosted.host.state == "off"
    ctx.settings.streaming.enabled = True
    hosted.host.check()
    until(lambda: hosted.host.running())
    assert len(hosted.sources) == 2


def test_no_key_means_end_of_day_prices_said_once(ctx, ada):
    h = Hosted(ctx, fail=StreamConfigError("no key"))
    h.host.start_hosted()
    try:
        until(lambda: notices(ctx))
        assert h.host.state == "no_key" and h.host.error is None
        [told] = notices(ctx)
        assert told["user_id"] == ada and "end of day" in told["title"]
        # a restart, and another look a day later, say nothing more
        again = Hosted(ctx, fail=StreamConfigError("no key"))
        again.host.check()
        h.clock.advance(timedelta(hours=25))
        h.host.check()
        assert len(notices(ctx)) == 1
    finally:
        h.host.stop_hosted()


def test_a_key_without_the_stream_is_not_asked_again_and_again(ctx, ada):
    h = Hosted(ctx, fail=StreamAuthError("403"))
    h.host.check()
    until(lambda: h.host.state == "not_included")
    until(lambda: not h.host.running())
    h.host.check()
    assert len(h.sources) == 1
    # a new key is tried at once
    ctx.settings.sources.eodhd.api_key = "another-key"  # type: ignore[assignment]
    h.host.check()
    until(lambda: len(h.sources) == 2)
    until(lambda: notices(ctx))
    h.host.stop_hosted()
    assert len(notices(ctx)) == 1


def test_a_stream_that_fails_comes_back_after_a_while(ctx, ada):
    h = Hosted(ctx, fail=RuntimeError("boom"))
    h.host.check()
    until(lambda: h.host.state == "failed" and not h.host.running())
    h.host.check()
    assert len(h.sources) == 1
    h.fail = None
    h.clock.advance(timedelta(seconds=301))
    h.host.check()
    until(lambda: h.host.running())
    assert h.host.state == "live" and h.host.error is None
    h.host.stop_hosted()


def test_a_live_price_fires_the_key_holder_s_alert(hosted, ada, ctx, monkeypatch):
    sent: list = []
    monkeypatch.setattr(hosted.host._alerts, "_publisher", lambda _state: sent.append)
    with ctx.state() as state:
        state.execute(
            "INSERT INTO price_alert_rules (id, owner_id, target_kind, ticker, condition, level,"
            " enabled, created_at, updated_at, trigger_mode)"
            " VALUES ('pal_a', ?, 'ticker', 'A.US', 'crosses_above', 100.0, 1, 'x', 'x', 'every')",
            [ada],
        )
    hosted.host.check()
    until(lambda: hosted.sources[0].asked)

    def price(value: float, second: int) -> None:
        at = NOW + timedelta(seconds=second)
        hosted.sources[0].queue.append(TradeTick("A.US", at, value, 1, "fake"))
        until(lambda: (p := hosted.host.feed.board.get("A.US")) is not None and p.at == at)
        hosted.host.check()

    price(99.0, 1)
    assert sent == []
    price(101.0, 2)
    assert [e.title for e in sent] == ["A.US crossed above 100"]
    # the market is closed: no alert on a late print
    hosted.clock.set(NOW + timedelta(hours=8))
    price(98.0, 3)
    price(102.0, 4)
    assert len(sent) == 1
