"""Streamed bars into the lake's :class:`~stonks.store.bars.BarStore`
(roadmap 21.1).

:class:`BarWriter` buffers closed bars and upserts them in batches. The
store keeps the last write per ``(ticker, timestamp, interval)``, so writing
a bar again (a replay, a restart, a REST backfill of the same minutes) never
duplicates it. Inside one batch the last bar per key wins too.

A delayed bar (built from delayed quotes) is never written. The ``bars``
table has no flag for it, so every later reader would take it for a live
bar stamped at the wrong minute. It is counted in
:attr:`BarWriter.delayed_skipped`. The stream runner notes those minutes
as a ``delayed`` gap, and its REST backfill fills them every
``delayed_backfill_seconds``.

With a :class:`~stonks.streaming.quality.StreamQualityGate` every batch
passes the ingest's quality checks first (REQ-ADV-STREAM-12): rejected
bars go to ``quarantined_bars`` and never reach the store, and a stored
bar the batch shows to be a spike is moved there too. A failed quarantine
write is counted in :attr:`BarWriter.quarantine_errors` and never blocks
the clean bars.

A failed write keeps the buffer, so the next flush tries again and no bar
is lost to a short store error. Timestamps are stored as naive UTC, like
every other bar.

DuckDB allows one writing process per lake file. Run the writer in the
process that owns the lake, or point it at the Parquet bar store, which
other processes can read while it writes.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

import pandas as pd

from stonks.core.interval import Interval
from stonks.core.stream import StreamBar
from stonks.logging import get_logger
from stonks.store.bar_writes import STREAM_SOURCE, write_tag
from stonks.store.bars import BAR_COLUMNS
from stonks.store.stream_bars import COVERAGE_COLUMN

if TYPE_CHECKING:
    from stonks.streaming.quality import QualitySplit, StreamQualityGate

_log = get_logger("stonks.streaming.writer")


class BarSink(Protocol):
    """Where the writer puts bars: a :class:`~stonks.store.bars.BarStore`,
    or :class:`~stonks.streaming.lane.LaneBarSink`, which writes through the
    app's ``lake_write`` lane."""

    def upsert(self, frame: pd.DataFrame) -> int: ...

    def delete(self, ticker: str, interval: Interval, timestamps: Iterable[Any]) -> int: ...


class BarWriter:
    def __init__(
        self,
        store: BarSink,
        *,
        interval: Interval = Interval.MIN_1,
        flush_bars: int = 500,
        flush_every: timedelta = timedelta(seconds=5),
        quality: StreamQualityGate | None = None,
    ) -> None:
        self.store = store
        self.quality = quality
        self.interval = interval
        self.flush_bars = max(1, flush_bars)
        self.flush_every = flush_every
        self._buffer: dict[tuple[str, datetime], StreamBar] = {}
        self._last_flush: datetime | None = None
        self.bars_written = 0
        self.flushes = 0
        self.failed_flushes = 0
        self.delayed_skipped = 0
        self.bars_quarantined = 0
        self.quarantine_errors = 0

    @property
    def pending(self) -> int:
        return len(self._buffer)

    def add(self, bars: Iterable[StreamBar]) -> None:
        for bar in bars:
            if bar.interval != self.interval:
                raise ValueError(
                    f"this writer stores {self.interval.code} bars, got {bar.interval.code}"
                )
            if bar.delayed:
                self.delayed_skipped += 1
                continue
            self._buffer[(bar.ticker, bar.timestamp)] = bar

    def maybe_flush(self, now: datetime) -> int:
        """Flush when ``flush_bars`` are waiting or ``flush_every`` passed
        since the last flush. Returns how many bars were written."""
        if self._last_flush is None:
            self._last_flush = now
        if self.pending >= self.flush_bars or (
            self._buffer and now - self._last_flush >= self.flush_every
        ):
            written = self.flush()
            self._last_flush = now
            return written
        return 0

    def flush(self) -> int:
        """Write every buffered bar. Raises the store's error and keeps the
        buffer when the write fails."""
        if not self._buffer:
            return 0
        bars = list(self._buffer.values())
        frame = bars_frame(bars, self.interval)
        split = self.quality.split(frame, self.interval) if self.quality is not None else None
        clean = split.clean if split is not None else frame
        try:
            if not clean.empty:
                with write_tag(self.store, STREAM_SOURCE):
                    self.store.upsert(clean)
        except Exception:
            self.failed_flushes += 1
            raise
        self._buffer.clear()
        self.flushes += 1
        self.bars_written += len(clean)
        if split is not None:
            self._quarantine(split)
        return len(clean)

    def _quarantine(self, split: QualitySplit) -> None:
        """Move rejected rows and stored spikes to quarantine. Never raises:
        the clean bars are already written."""
        gate = self.quality
        assert gate is not None
        rows = gate.to_quarantine(split)
        if not rows.empty:
            try:
                if gate.quarantine is not None:
                    gate.quarantine(rows, self.interval)
            except Exception as exc:
                self.quarantine_errors += 1
                _log.warning("stream.quarantine_failed", rows=len(rows), error=str(exc))
            else:
                self.bars_quarantined += len(rows)
                _log.warning(
                    "stream.bars_quarantined",
                    rows=len(rows),
                    tickers=sorted(set(rows["ticker"]))[:20],
                    kept=gate.quarantine is not None,
                    reasons=sorted(set(",".join(rows["reasons"]).split(","))),
                )
        for ticker, group in split.stored_spikes.groupby("ticker", sort=False):
            try:
                self.store.delete(str(ticker), self.interval, list(group["timestamp"]))
            except Exception as exc:
                self.quarantine_errors += 1
                _log.warning("stream.spike_delete_failed", ticker=str(ticker), error=str(exc))
        gate.commit(split)


def bars_frame(bars: Sequence[StreamBar], interval: Interval) -> pd.DataFrame:
    """``bars`` as a frame with :data:`~stonks.store.bars.BAR_COLUMNS` and
    what each volume covers (``stream_bars.coverage``)."""
    rows = [
        (
            b.ticker,
            b.timestamp.astimezone(UTC).replace(tzinfo=None),
            interval.code,
            b.open,
            b.high,
            b.low,
            b.close,
            b.adj_close,
            int(b.volume),
        )
        for b in bars
    ]
    frame = pd.DataFrame(rows, columns=list(BAR_COLUMNS))
    frame["timestamp"] = pd.to_datetime(frame["timestamp"])
    frame["volume"] = frame["volume"].astype("int64")
    frame[COVERAGE_COLUMN] = [b.coverage for b in bars]
    return frame
