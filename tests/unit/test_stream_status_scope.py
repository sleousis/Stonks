"""Stream status scoping (REQ-ADV-STREAM-21) and the symbol cap in it
(REQ-ADV-STREAM-17): everyone sees states and counts, only admins see the
subscribed tickers."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest

from stonks.app.context import AppContext
from stonks.app.stream import StreamService
from stonks.auth.principal import Principal
from stonks.config import Settings
from stonks.engine.status import EngineStatusStore
from stonks.streaming.health import StreamHealth

NOW = datetime(2026, 9, 28, 14, 0, tzinfo=UTC)


def principal(role: str) -> Principal:
    return Principal.create(
        user_id="u1",
        kind="human",
        role=role,  # type: ignore[arg-type]
        scopes=["read", "paper", "trade", "lab", "admin"],
        mfa_fresh=True,
        via="session",
    )


def health() -> StreamHealth:
    h = StreamHealth(
        source="eodhd",
        state="streaming",
        tickers=["AAPL.US", "MSFT.US"],
        symbol_limit=2,
        symbols_refused=["NVDA.US"],
        future_ticks=3,
        bars_quarantined=1,
        recording="stopped",
    )
    h.last_event_at = NOW - timedelta(seconds=2)
    return h


@pytest.fixture
def ctx(tmp_path) -> Iterator[AppContext]:
    base = Settings()
    settings = base.model_copy(
        update={
            "lake": base.lake.model_copy(update={"path": tmp_path / "lake.duckdb"}),
            "state": base.state.model_copy(update={"path": tmp_path / "state.sqlite"}),
        }
    )
    context = AppContext(settings)
    context.start()
    EngineStatusStore(settings.state.path).write(
        {
            "engine_id": "intraday",
            "calendar": "24/7",
            "state": "streaming",
            "driver": {},
            "stream": health().snapshot(),
        },
        now=NOW,
    )
    try:
        yield context
    finally:
        context.close()


def service(ctx: AppContext, hosted=None) -> StreamService:
    return StreamService(ctx, clock=lambda: NOW, hosted=hosted)


@pytest.mark.parametrize("role", ["viewer", "trader"])
def test_viewers_and_traders_see_counts_but_no_tickers(ctx, role):
    view = service(ctx).status(principal(role))
    [engine] = view.engines
    stream = engine.stream
    assert stream is not None
    assert stream.tickers is None
    assert stream.symbols == 2
    assert stream.symbol_limit == 2
    assert stream.symbols_refused == 1
    assert stream.future_ticks == 3
    assert stream.bars_quarantined == 1
    assert stream.recording == "stopped"
    assert stream.state == "streaming"
    dumped = view.model_dump_json()
    assert "AAPL.US" not in dumped and "NVDA.US" not in dumped


def test_an_admin_sees_the_tickers(ctx):
    [engine] = service(ctx).status(principal("admin")).engines
    assert engine.stream is not None
    assert engine.stream.tickers == ["AAPL.US", "MSFT.US"]


def test_the_in_app_stream_is_scoped_the_same_way(ctx):
    hosted = lambda: (health(), True)  # noqa: E731
    viewer = service(ctx, hosted).status(principal("viewer")).app_stream
    admin = service(ctx, hosted).status(principal("admin")).app_stream
    assert viewer is not None and admin is not None
    assert viewer.tickers is None and viewer.symbols == 2 and viewer.connected
    assert admin.tickers == ["AAPL.US", "MSFT.US"]


def test_no_in_app_stream_reads_as_null(ctx):
    assert service(ctx).status(principal("admin")).app_stream is None
    assert service(ctx, lambda: (None, False)).status(principal("admin")).app_stream is None


def test_health_round_trips_the_new_fields():
    back = StreamHealth.from_snapshot(health().snapshot())
    assert back.tickers == ["AAPL.US", "MSFT.US"]
    assert back.symbol_limit == 2
    assert back.symbols_refused == ["NVDA.US"]
    assert back.future_ticks == 3
    assert back.bars_quarantined == 1
    assert back.recording == "stopped"
