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

Before the store, each batch goes through the ingest quality checks
(:class:`~stonks.ingest.quality.BarQualityChecker`, REQ-DATA-INT-5) when
the writer has one. A rejected bar never reaches the store: it goes to the
``quarantine`` sink, which :func:`lake_quarantine` points at the same
``quarantined_bars`` table the REST ingest uses (``run_id`` empty, as no
ingest run wrote it). Streaming stays off by default.

A failed write keeps the buffer, so the next flush tries again and no bar
is lost to a short store error. Timestamps are stored as naive UTC, like
every other bar.

DuckDB allows one writing process per lake file. Run the writer in the
process that owns the lake, or point it at the Parquet bar store, which
other processes can read while it writes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.core.stream import StreamBar
from stonks.ingest.quality import BarQualityChecker, quarantine_bars
from stonks.logging import get_logger
from stonks.store.bar_writes import STREAM_SOURCE, write_tag
from stonks.store.bars import BAR_COLUMNS, BarStore

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.streaming.writer")

#: Takes rejected bars (the bar columns plus ``reasons``) and keeps them.
QuarantineSink = Callable[[pd.DataFrame], object]


def lake_quarantine(lake: DuckDBLake, *, source: str, interval: Interval = Interval.MIN_1):
    """A sink writing rejected streamed bars to the lake's
    ``quarantined_bars``, like the REST ingest (no ingest run, so no
    ``run_id``)."""

    def sink(rows: pd.DataFrame) -> int:
        return quarantine_bars(lake, rows, run_id=None, interval=interval, source=source)

    return sink


class BarWriter:
    def __init__(
        self,
        store: BarStore,
        *,
        interval: Interval = Interval.MIN_1,
        flush_bars: int = 500,
        flush_every: timedelta = timedelta(seconds=5),
        quality: BarQualityChecker | None = None,
        quarantine: QuarantineSink | None = None,
    ) -> None:
        self.store = store
        #: Checks each batch before the store (``None``: no checks).
        self.quality = quality
        #: Where rejected bars go (``None``: they are logged and dropped).
        self.quarantine = quarantine
        self.bars_quarantined = 0
        #: Per ticker, the last written bars (the spike rule's history).
        self._recent: dict[str, pd.DataFrame] = {}
        self.interval = interval
        self.flush_bars = max(1, flush_bars)
        self.flush_every = flush_every
        self._buffer: dict[tuple[str, datetime], StreamBar] = {}
        self._last_flush: datetime | None = None
        self.bars_written = 0
        self.flushes = 0
        self.failed_flushes = 0
        self.delayed_skipped = 0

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
        frame = bars_frame(self._buffer.values(), self.interval)
        rejected = frame.iloc[0:0].assign(reasons=pd.Series(dtype=object))
        stored_spikes = rejected
        if self.quality is not None:
            history = self._history(frame)
            batch = self.quality.check(frame, interval=self.interval, history=history)
            mask = np.asarray(batch.rejected_mask, dtype=bool)
            rejected = frame.loc[mask].assign(reasons=np.asarray(batch.reasons)[mask])
            frame = cast(pd.DataFrame, frame.loc[~mask])
            stored_spikes = _stored_rows(history, batch.stored_spikes)
        try:
            if not frame.empty:
                with write_tag(self.store, STREAM_SOURCE):
                    self.store.upsert(frame)
            if not stored_spikes.empty:
                for ticker, rows in stored_spikes.groupby("ticker", sort=False):
                    self.store.delete(str(ticker), self.interval, list(rows["timestamp"]))
            bad = [r for r in (rejected, stored_spikes) if not r.empty]
            if bad:
                self._quarantine(pd.concat(bad, ignore_index=True))
        except Exception:
            self.failed_flushes += 1
            raise
        self._buffer.clear()
        self._remember(frame, stored_spikes)
        self.flushes += 1
        self.bars_written += len(frame)
        self.bars_quarantined += len(rejected) + len(stored_spikes)
        return len(frame)

    def _history(self, frame: pd.DataFrame) -> pd.DataFrame | None:
        """The last written bars of the batch's tickers: the spike rule's
        context, kept in memory so a flush reads nothing back."""
        parts = [self._recent[t] for t in frame["ticker"].unique() if t in self._recent]
        return pd.concat(parts, ignore_index=True) if parts else None

    def _remember(self, written: pd.DataFrame, removed: pd.DataFrame) -> None:
        if self.quality is None:
            return
        keep = self.quality.config.history_bars
        for ticker, rows in written.groupby("ticker", sort=False):
            old = self._recent.get(str(ticker))
            tail = rows if old is None else pd.concat([old, rows], ignore_index=True)
            self._recent[str(ticker)] = cast(pd.DataFrame, tail.sort_values("timestamp").tail(keep))
        for ticker, rows in removed.groupby("ticker", sort=False):
            old = self._recent.get(str(ticker))
            if old is not None:
                kept = old.loc[~old["timestamp"].isin(rows["timestamp"])]
                self._recent[str(ticker)] = cast(pd.DataFrame, kept)

    def _quarantine(self, rejected: pd.DataFrame) -> None:
        _log.warning(
            "stream.bars_quarantined",
            bars=len(rejected),
            tickers=sorted(set(rejected["ticker"]))[:20],
            kept=self.quarantine is not None,
        )
        if self.quarantine is not None:
            self.quarantine(rejected)


def _stored_rows(
    history: pd.DataFrame | None, spikes: list[tuple[str, pd.Timestamp]]
) -> pd.DataFrame:
    """The written bars the batch showed to be one-bar spikes, as rows
    with ``reasons``, ready to quarantine and delete."""
    if history is None or history.empty or not spikes:
        return pd.DataFrame(columns=[*BAR_COLUMNS, "reasons"])
    wanted = {(t, pd.Timestamp(ts)) for t, ts in spikes}
    keys = zip(history["ticker"], pd.to_datetime(history["timestamp"]), strict=True)
    hit = [(t, ts) in wanted for t, ts in keys]
    return history[hit].assign(reasons="price_spike")


def bars_frame(bars: Iterable[StreamBar], interval: Interval) -> pd.DataFrame:
    """``bars`` as a frame with :data:`~stonks.store.bars.BAR_COLUMNS`."""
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
    return frame
