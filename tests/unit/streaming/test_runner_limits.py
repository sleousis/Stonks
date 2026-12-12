"""Runner limits: the symbol cap (REQ-ADV-STREAM-17), future ticks and
DST minute boundaries (REQ-ADV-STREAM-20), a recording that stops on a full
disk (REQ-ADV-STREAM-18) and quality checks on streamed bars
(REQ-ADV-STREAM-12)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta

import pytest

from stonks.core.clock import FakeClock
from stonks.core.interval import Interval
from stonks.core.stream import StreamBar, StreamEvent, TradeTick
from stonks.ingest.quality import BarQualityChecker
from stonks.notify import Notification
from stonks.scheduling.calendar import get_calendar
from stonks.scheduling.metrics import render_prometheus
from stonks.streaming.base import StreamContext, StreamingSource
from stonks.streaming.health import StreamHealth, stream_metric_families
from stonks.streaming.quality import StreamQualityGate, lake_quarantine
from stonks.streaming.recorder import StreamRecorder
from stonks.streaming.runner import StreamRunner
from stonks.streaming.settings import StreamingSettings

OPEN = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
LO, HI = datetime(2026, 1, 1), datetime(2027, 1, 1)


class ScriptSource(StreamingSource):
    """Yields ``(clock time, event)`` pairs: the clock is set to the first
    item before the event comes, so an event can be stamped ahead of it."""

    source_id = "script"
    finite = True

    def __init__(self, items, clock: FakeClock):
        self.items = list(items)
        self.clock = clock
        self.asked: list[str] = []

    @classmethod
    def from_settings(cls, ctx: StreamContext):  # pragma: no cover
        raise NotImplementedError

    def stream(self, tickers: Sequence[str]) -> Iterator[StreamEvent]:
        self.asked = list(tickers)
        for now, event in self.items:
            self.clock.set(now)
            yield event

    def close(self) -> None:
        pass


def cfg(**kw) -> StreamingSettings:
    base = {"tickers": ["A.US"], "bar_grace_seconds": 0, "backfill": False}
    base.update(kw)
    return StreamingSettings.model_validate(base)


def trade(when: datetime, price: float = 10.0, ticker: str = "A.US") -> TradeTick:
    return TradeTick(ticker, when, price, 1, "script")


def make(items, settings: StreamingSettings, **kw) -> tuple[StreamRunner, ScriptSource]:
    clock = FakeClock(items[0][0] if items else OPEN)
    src = ScriptSource(items, clock)
    return StreamRunner(src, settings, clock=clock, sleep=lambda _s: None, **kw), src


# ---- the symbol cap (REQ-ADV-STREAM-17) ---------------------------------------------


def test_the_stream_subscribes_at_most_the_cap_and_refuses_the_rest(caplog):
    tickers = ["A.US", "B.US", "C.US", "D.US"]
    r, src = make([(OPEN, trade(OPEN))], cfg(tickers=tickers, max_symbols=2))
    health = r.run()
    assert src.asked == ["A.US", "B.US"]
    assert health.tickers == ["A.US", "B.US"]
    assert health.symbol_limit == 2
    assert health.symbols_refused == ["C.US", "D.US"]
    snap = health.snapshot()
    assert snap["symbols"] == {"subscribed": 2, "limit": 2, "refused": 2}
    assert snap["tickers"] == ["A.US", "B.US"]


def test_duplicate_tickers_count_once():
    r, src = make([(OPEN, trade(OPEN))], cfg(tickers=["A.US", "A.US", "B.US"], max_symbols=2))
    health = r.run()
    assert src.asked == ["A.US", "B.US"]
    assert health.symbols_refused == []


def test_the_cap_applies_to_tickers_set_after_construction():
    """The engine sets ``runner.tickers`` from its universe after building it."""
    r, src = make([(OPEN, trade(OPEN))], cfg(max_symbols=1))
    r.tickers = ["X.US", "Y.US"]
    r.run()
    assert src.asked == ["X.US"]


def test_the_symbol_cap_shows_in_the_metrics():
    health = StreamHealth(source="eodhd", tickers=["A.US"], symbol_limit=50)
    health.symbols_refused = ["B.US"]
    text = render_prometheus(stream_metric_families(health))
    assert 'stonks_stream_symbols{source="eodhd"} 1' in text
    assert 'stonks_stream_symbol_limit{source="eodhd"} 50' in text
    assert 'stonks_stream_symbols_refused{source="eodhd"} 1' in text


# ---- future ticks and DST (REQ-ADV-STREAM-20) ---------------------------------------


def test_a_tick_stamped_beyond_the_tolerance_is_dropped_and_counted():
    seen: list[StreamEvent] = []
    r, _ = make(
        [
            (OPEN, trade(OPEN + timedelta(seconds=1))),  # inside 5 s: kept
            (OPEN, trade(OPEN + timedelta(minutes=3), 99.0)),  # 3 min ahead: dropped
            (OPEN + timedelta(seconds=70), trade(OPEN + timedelta(seconds=70), 11.0)),
        ],
        cfg(future_tolerance_seconds=5),
        subscribers=[seen.append],
    )
    bars: list[StreamBar] = []
    r.bar_subscribers.append(bars.append)
    health = r.run()
    assert health.future_ticks == 1
    assert health.snapshot()["future_ticks"] == 1
    assert [b.close for b in bars] == [10.0, 11.0]
    assert all(getattr(e, "price", None) != 99.0 for e in seen)
    text = render_prometheus(stream_metric_families(health))
    assert 'stonks_stream_future_ticks_total{source="script"} 1' in text


@pytest.mark.parametrize(
    ("day", "open_utc"),
    [
        (datetime(2026, 3, 6, tzinfo=UTC), datetime(2026, 3, 6, 14, 30, tzinfo=UTC)),  # EST
        (datetime(2026, 3, 9, tzinfo=UTC), datetime(2026, 3, 9, 13, 30, tzinfo=UTC)),  # EDT
        (datetime(2026, 10, 30, tzinfo=UTC), datetime(2026, 10, 30, 13, 30, tzinfo=UTC)),
        (datetime(2026, 11, 2, tzinfo=UTC), datetime(2026, 11, 2, 14, 30, tzinfo=UTC)),
    ],
)
def test_minute_bars_start_on_the_exchange_open_on_both_sides_of_dst(day, open_utc):
    session = get_calendar("XNYS").session(day.date())
    assert session is not None and session.open == open_utc
    first = session.open + timedelta(seconds=0.4)
    r, _ = make(
        [
            (first, trade(first, 10.0)),
            (first + timedelta(seconds=61), trade(first + timedelta(seconds=61), 11.0)),
        ],
        cfg(),
    )
    bars: list[StreamBar] = []
    r.bar_subscribers.append(bars.append)
    r.run()
    assert [b.timestamp for b in bars] == [open_utc, open_utc + timedelta(minutes=1)]


# ---- a full disk stops the recording (REQ-ADV-STREAM-18) ------------------------------


class FullDisk(StreamRecorder):
    def _write_chunk(self, rows, target):  # type: ignore[override]
        raise OSError(28, "No space left on device")


def test_a_full_disk_stops_recording_with_an_alert_and_the_stream_goes_on(tmp_path, lake):
    alerts: list[Notification] = []
    clock = FakeClock(OPEN)
    recorder = FullDisk(tmp_path / "rec", chunk_events=1, clock=clock)
    items = [(OPEN + timedelta(seconds=s), trade(OPEN + timedelta(seconds=s))) for s in (1, 61)]
    src = ScriptSource(items, clock)
    r = StreamRunner(
        src,
        cfg(),
        store=lake.bar_store,
        recorder=recorder,
        clock=clock,
        sleep=lambda _s: None,
        alert=alerts.append,
    )
    health = r.run()
    assert health.recording == "stopped"
    assert "No space left" in (health.recording_error or "")
    assert health.events["trade"] == 2
    assert health.bars_written == 2
    assert len(alerts) == 1
    assert alerts[0].level == "error"
    assert "recording" in alerts[0].title
    assert health.snapshot()["recording"] == {"state": "stopped", "error": health.recording_error}


def test_recording_state_is_on_while_it_records_and_off_without_a_recorder(tmp_path):
    clock = FakeClock(OPEN)
    rec = StreamRecorder(tmp_path / "rec", clock=clock)
    src = ScriptSource([(OPEN, trade(OPEN))], clock)
    r = StreamRunner(src, cfg(), recorder=rec, clock=clock, sleep=lambda _s: None)
    assert r.health.recording == "on"
    r.run()
    assert rec.events_written == 1
    r2, _ = make([(OPEN, trade(OPEN))], cfg())
    assert r2.health.recording == "off"


# ---- quality checks in the runner (REQ-ADV-STREAM-12) -------------------------------


def test_the_runner_quarantines_a_spike_and_counts_it(lake):
    items = []
    for m in range(32):
        price = 50.0 if m == 30 else 10.0 + 0.01 * (m % 3)
        when = OPEN + timedelta(minutes=m, seconds=1)
        items.append((when, trade(when, price)))
    gate = StreamQualityGate(BarQualityChecker(), quarantine=lake_quarantine(lake))
    r, _ = make(items, cfg(flush_bars=1000), store=lake.bar_store, quality=gate)
    health = r.run()
    assert health.bars_quarantined == 1
    assert health.snapshot()["bars_quarantined"] == 1
    assert list(lake.quarantined_bars()["reasons"]) == ["price_spike"]
    assert 50.0 not in set(lake.get_bars("A.US", Interval.MIN_1, LO, HI)["close"])
    text = render_prometheus(stream_metric_families(health))
    assert 'stonks_stream_bars_quarantined_total{source="script"} 1' in text


def test_the_future_check_can_be_turned_off():
    r, _ = make([(OPEN, trade(OPEN + timedelta(minutes=3)))], cfg(future_tolerance_seconds=None))
    assert r.run().future_ticks == 0
