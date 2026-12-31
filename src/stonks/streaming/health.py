"""Health of a running stream (roadmap 21.1).

:class:`StreamHealth` is the runner's live record: state, connects and
disconnects, events per kind, bars written, late ticks, gaps and their
backfills, the last error, and whether the source sends only delayed data
(:attr:`StreamHealth.delayed_only`, an IBKR account without a market data
subscription). :meth:`StreamHealth.snapshot` gives a JSON
view, and :func:`stream_metric_families` the Prometheus families, rendered
by :func:`stonks.scheduling.metrics.render_prometheus` like every other
metric. Labels carry the source id, never a key or an account.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from stonks.core.stream import Heartbeat, QuoteTick, StreamBar, StreamEvent
from stonks.scheduling.metrics import MetricFamily, Sample

StreamState = Literal["idle", "connecting", "streaming", "backoff", "stopped", "failed"]
STREAM_STATES: tuple[StreamState, ...] = (
    "idle",
    "connecting",
    "streaming",
    "backoff",
    "stopped",
    "failed",
)
GapReason = Literal["startup", "disconnect", "stale", "delayed"]
#: What went wrong last, as a closed set a person's sentence is picked from
#: (``app/stream.py``). ``login``: the vendor refused the credentials.
StreamProblem = Literal["login", "disconnect", "stale", "bar_write", "backfill"]
STREAM_PROBLEMS: tuple[StreamProblem, ...] = (
    "login",
    "disconnect",
    "stale",
    "bar_write",
    "backfill",
)
GAP_REASONS: tuple[GapReason, ...] = ("startup", "disconnect", "stale", "delayed")
RecordingState = Literal["off", "on", "stopped"]
RECORDING_STATES: tuple[RecordingState, ...] = ("off", "on", "stopped")
_KINDS = ("trade", "quote", "bar", "heartbeat")


@dataclass
class Gap:
    """A stretch with no stream bars in the lake: no data at all, or for
    ``delayed`` only delayed bars, which stay out. ``backfilled`` is ``None`` until a
    backfill ran (or when none was needed), then whether every ticker came back
    with bars. ``False`` too when no backfill is set up."""

    start: datetime
    end: datetime | None
    reason: GapReason
    backfilled: bool | None = None
    #: The tickers it covers, ``None`` for every subscribed one. After a
    #: partial backfill the ones still missing.
    tickers: tuple[str, ...] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat() if self.end else None,
            "reason": self.reason,
            "backfilled": self.backfilled,
            "tickers": list(self.tickers) if self.tickers is not None else None,
        }


@dataclass
class StreamHealth:
    source: str
    state: StreamState = "idle"
    started_at: datetime | None = None
    connected_at: datetime | None = None
    connects: int = 0
    disconnects: int = 0
    events: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_KINDS, 0))
    #: The last trade, quote or bar (heartbeats do not count).
    last_event_at: datetime | None = None
    #: Feeds that send nothing while their market is open. The others may go on.
    silent_feeds: list[str] = field(default_factory=list)
    last_heartbeat_at: datetime | None = None
    bars_written: int = 0
    #: Bars the quality checks kept out of the store (REQ-DATA-INT-5).
    bars_quarantined: int = 0
    late_ticks: int = 0
    write_errors: int = 0
    subscriber_errors: int = 0
    backfills_ok: int = 0
    backfills_failed: int = 0
    gaps: deque[Gap] = field(default_factory=lambda: deque[Gap](maxlen=50))
    gaps_total: dict[str, int] = field(default_factory=lambda: dict.fromkeys(GAP_REASONS, 0))
    #: The last error's raw text (logs and admins) and its kind.
    last_error: str | None = None
    last_problem: StreamProblem | None = None
    #: Delayed quotes and bars received.
    delayed_events: int = 0
    #: Trades, live quotes and live bars received.
    live_events: int = 0
    #: The tickers subscribed (after the symbol cap) and the cap itself.
    tickers: list[str] = field(default_factory=list)
    symbol_limit: int | None = None
    #: Subscriptions in use, as the vendor counts them: a ticker with trades
    #: and quotes counts twice (REQ-LEAD-LIVE-3).
    symbols: int = 0
    #: Tickers refused because the cap was reached (REQ-ADV-STREAM-17).
    symbols_refused: list[str] = field(default_factory=list)
    #: Ticks stamped too far ahead of the clock, dropped (REQ-ADV-STREAM-20).
    future_ticks: int = 0
    #: The recorder: ``off``, ``on`` or ``stopped`` after a write failed
    #: (a full disk), with the reason (REQ-ADV-STREAM-18).
    recording: RecordingState = "off"
    recording_error: str | None = None
    #: Tickers that miss minutes of the running session, with what is
    #: missing (``streaming/gaps.py``). Nothing opens on them.
    marked: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    def note_error(self, problem: StreamProblem, text: str) -> None:
        """Keep the last error: its kind and its raw text."""
        self.last_problem = problem
        self.last_error = text

    def count(self, event: StreamEvent, now: datetime) -> None:
        self.events[event.kind] = self.events.get(event.kind, 0) + 1
        if isinstance(event, Heartbeat):
            self.last_heartbeat_at = now
            return
        self.last_event_at = now
        if isinstance(event, (QuoteTick, StreamBar)) and event.delayed:
            self.delayed_events += 1
        else:
            self.live_events += 1

    @property
    def delayed_only(self) -> bool:
        """The source sent delayed data and nothing live."""
        return self.delayed_events > 0 and self.live_events == 0

    @property
    def gaps_open(self) -> int:
        """Gaps (of the last ones kept) that no backfill has filled so far."""
        return sum(1 for gap in list(self.gaps) if gap.backfilled is False)

    def add_gap(self, gap: Gap) -> None:
        """Keep ``gap``. A full list drops the oldest one that is not open, so
        later gaps never hide one that still misses its bars."""
        if len(self.gaps) == self.gaps.maxlen:
            for i, old in enumerate(self.gaps):
                if old.backfilled is not False:
                    del self.gaps[i]
                    break
        self.gaps.append(gap)
        self.gaps_total[gap.reason] = self.gaps_total.get(gap.reason, 0) + 1

    def snapshot(self) -> dict[str, Any]:
        def iso(when: datetime | None) -> str | None:
            return when.isoformat() if when else None

        return {
            "source": self.source,
            "state": self.state,
            "started_at": iso(self.started_at),
            "connected_at": iso(self.connected_at),
            "connects": self.connects,
            "disconnects": self.disconnects,
            "events": dict(self.events),
            "last_event_at": iso(self.last_event_at),
            "silent_feeds": list(self.silent_feeds),
            "last_heartbeat_at": iso(self.last_heartbeat_at),
            "bars_written": self.bars_written,
            "bars_quarantined": self.bars_quarantined,
            "late_ticks": self.late_ticks,
            "write_errors": self.write_errors,
            "subscriber_errors": self.subscriber_errors,
            "backfills": {"ok": self.backfills_ok, "failed": self.backfills_failed},
            # copied first: the status is read while the stream adds gaps
            "gaps": [g.as_dict() for g in list(self.gaps)],
            "gaps_total": dict(self.gaps_total),
            "gaps_open": self.gaps_open,
            "last_error": self.last_error,
            "last_problem": self.last_problem,
            "delayed_events": self.delayed_events,
            "live_events": self.live_events,
            "delayed_only": self.delayed_only,
            "tickers": list(self.tickers),
            "symbols": {
                "subscribed": self.symbols or len(self.tickers),
                "limit": self.symbol_limit,
                "refused": len(self.symbols_refused),
            },
            "symbols_refused": list(self.symbols_refused),
            "future_ticks": self.future_ticks,
            "recording": {"state": self.recording, "error": self.recording_error},
            "marked": list(self.marked),
        }

    @classmethod
    def from_snapshot(cls, data: Mapping[str, Any]) -> StreamHealth:
        """Back from :meth:`snapshot`, for a process that reads another
        one's health (the API reads the engine's status row, 21.3.4)."""

        def when(key: str) -> datetime | None:
            value = data.get(key)
            return datetime.fromisoformat(value) if isinstance(value, str) else None

        state = data.get("state")
        backfills = data.get("backfills") or {}
        symbols = data.get("symbols") or {}
        recording = data.get("recording") or {}
        rec_state = recording.get("state")
        limit = symbols.get("limit")
        problem = data.get("last_problem")
        health = cls(
            source=str(data.get("source") or "unknown"),
            state=state if state in STREAM_STATES else "idle",
            started_at=when("started_at"),
            connected_at=when("connected_at"),
            connects=int(data.get("connects") or 0),
            disconnects=int(data.get("disconnects") or 0),
            last_event_at=when("last_event_at"),
            silent_feeds=[str(f) for f in data.get("silent_feeds") or []],
            last_heartbeat_at=when("last_heartbeat_at"),
            bars_written=int(data.get("bars_written") or 0),
            bars_quarantined=int(data.get("bars_quarantined") or 0),
            late_ticks=int(data.get("late_ticks") or 0),
            write_errors=int(data.get("write_errors") or 0),
            subscriber_errors=int(data.get("subscriber_errors") or 0),
            backfills_ok=int(backfills.get("ok") or 0),
            backfills_failed=int(backfills.get("failed") or 0),
            last_error=data.get("last_error"),
            last_problem=problem if problem in STREAM_PROBLEMS else None,
            delayed_events=int(data.get("delayed_events") or 0),
            live_events=int(data.get("live_events") or 0),
            tickers=[str(t) for t in data.get("tickers") or []],
            symbol_limit=int(limit) if limit is not None else None,
            symbols=int(symbols.get("subscribed") or 0),
            symbols_refused=[str(t) for t in data.get("symbols_refused") or []],
            future_ticks=int(data.get("future_ticks") or 0),
            recording=rec_state if rec_state in RECORDING_STATES else "off",
            recording_error=recording.get("error"),
            marked=[dict(m) for m in data.get("marked") or []],
        )
        health.events.update({str(k): int(v) for k, v in (data.get("events") or {}).items()})
        health.gaps_total.update(
            {str(k): int(v) for k, v in (data.get("gaps_total") or {}).items()}
        )
        for gap in data.get("gaps") or []:
            start = gap.get("start")
            if not isinstance(start, str):
                continue
            end = gap.get("end")
            reason = gap.get("reason")
            tickers = gap.get("tickers")
            health.gaps.append(
                Gap(
                    start=datetime.fromisoformat(start),
                    end=datetime.fromisoformat(end) if isinstance(end, str) else None,
                    reason=reason if reason in GAP_REASONS else "stale",
                    backfilled=gap.get("backfilled"),
                    tickers=tuple(str(t) for t in tickers) if tickers is not None else None,
                )
            )
        return health


def _ts(when: datetime | None) -> float:
    return when.timestamp() if when else 0.0


def stream_metric_families(health: StreamHealth) -> list[MetricFamily]:
    src = {"source": health.source}

    def one(name: str, help_: str, kind: Literal["gauge", "counter"], value: float):
        return MetricFamily(name, help_, kind, [Sample(float(value), src)])

    return [
        one(
            "stonks_stream_up",
            "1 while the stream delivers.",
            "gauge",
            1 if health.state == "streaming" else 0,
        ),
        MetricFamily(
            "stonks_stream_state",
            "The stream runner's state (1 for the current one).",
            "gauge",
            [Sample(1.0 if health.state == s else 0.0, {**src, "state": s}) for s in STREAM_STATES],
        ),
        one("stonks_stream_connects_total", "Connections opened.", "counter", health.connects),
        one("stonks_stream_disconnects_total", "Connections lost.", "counter", health.disconnects),
        MetricFamily(
            "stonks_stream_events_total",
            "Events received, by kind.",
            "counter",
            [Sample(float(n), {**src, "kind": k}) for k, n in sorted(health.events.items())],
        ),
        one(
            "stonks_stream_last_event_timestamp_seconds",
            "When the last trade, quote or bar arrived (0 for never).",
            "gauge",
            _ts(health.last_event_at),
        ),
        one(
            "stonks_stream_silent_feeds",
            "Feeds that send nothing while their market is open.",
            "gauge",
            len(health.silent_feeds),
        ),
        one(
            "stonks_stream_delayed_only",
            "1 while the source has sent delayed data and nothing live.",
            "gauge",
            1 if health.delayed_only else 0,
        ),
        one(
            "stonks_stream_delayed_events_total",
            "Delayed quotes and bars received.",
            "counter",
            health.delayed_events,
        ),
        one(
            "stonks_stream_bars_written_total",
            "Bars written to the bar store.",
            "counter",
            health.bars_written,
        ),
        one(
            "stonks_stream_bars_quarantined_total",
            "Bars the quality checks kept out of the bar store.",
            "counter",
            health.bars_quarantined,
        ),
        one(
            "stonks_stream_late_ticks_total",
            "Ticks dropped for a closed bar.",
            "counter",
            health.late_ticks,
        ),
        one(
            "stonks_stream_write_errors_total",
            "Failed bar writes (kept for retry).",
            "counter",
            health.write_errors,
        ),
        one(
            "stonks_stream_future_ticks_total",
            "Ticks dropped for a timestamp too far ahead of the clock.",
            "counter",
            health.future_ticks,
        ),
        one(
            "stonks_stream_symbols",
            "Subscriptions in use, trades and quotes counted apart as the vendor does.",
            "gauge",
            health.symbols or len(health.tickers),
        ),
        one(
            "stonks_stream_symbol_limit",
            "The most symbols the stream subscribes (0 for no limit).",
            "gauge",
            health.symbol_limit or 0,
        ),
        one(
            "stonks_stream_symbols_refused",
            "Symbols refused because the limit was reached.",
            "gauge",
            len(health.symbols_refused),
        ),
        one(
            "stonks_stream_marked_symbols",
            "Symbols with missing minutes in the running session. Nothing opens on them.",
            "gauge",
            len(health.marked),
        ),
        one(
            "stonks_stream_recording_stopped",
            "1 when the recording stopped after a write failed (a full disk).",
            "gauge",
            1 if health.recording == "stopped" else 0,
        ),
        MetricFamily(
            "stonks_stream_gaps_total",
            "Gaps in the stream, by reason.",
            "counter",
            [Sample(float(n), {**src, "reason": r}) for r, n in sorted(health.gaps_total.items())],
        ),
        one(
            "stonks_stream_gaps_open",
            "Gaps no REST backfill has filled so far.",
            "gauge",
            health.gaps_open,
        ),
        MetricFamily(
            "stonks_stream_backfills_total",
            "REST backfills of gaps, by result.",
            "counter",
            [
                Sample(float(health.backfills_ok), {**src, "result": "ok"}),
                Sample(float(health.backfills_failed), {**src, "result": "failed"}),
            ],
        ),
    ]
