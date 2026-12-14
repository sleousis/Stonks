"""Quality checks on streamed bars (REQ-ADV-STREAM-12).

:class:`StreamQualityGate` runs the ingest's
:class:`~stonks.ingest.quality.BarQualityChecker` on every batch the
:class:`~stonks.streaming.writer.BarWriter` flushes, so a streamed bar meets
the same rules as a REST bar:

- Rejected rows go to ``quarantined_bars`` (through the ``quarantine``
  callable, with no ingest run) and never reach the bar store.
- The spike rule needs context. The gate keeps the newest
  ``history_bars`` clean bars of each ticker it has passed, so after a
  short warm-up a one-bar spike that the next bar takes back is caught.
- When a batch's first bar takes back the move of the newest bar already
  written, that stored bar is a spike too: the writer moves it to
  quarantine and deletes it from the store, as the ingest does.

Warnings (a large move that holds, flat or zero-volume streaks) are only
counted. They can be real and never drop data.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

import pandas as pd

from stonks.core.interval import Interval
from stonks.ingest.quality import BarQualityChecker, quarantine_bars

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake

#: Writes rejected rows (bar columns plus ``reasons``) to quarantine.
QuarantineSink = Callable[[pd.DataFrame, Interval], object]
#: The asset class of a ticker, ``None`` when unknown (counts as equity).
AssetClassOf = Callable[[str], str | None]

_HISTORY_COLS = ("ticker", "timestamp", "open", "high", "low", "close", "adj_close", "volume")


@dataclass
class QualitySplit:
    """One batch sorted by the checker."""

    clean: pd.DataFrame
    #: Batch rows that failed, with a ``reasons`` column.
    rejected: pd.DataFrame
    #: Bars already written that the batch shows to be spikes, with ``reasons``.
    stored_spikes: pd.DataFrame
    warnings: int = 0


def lake_quarantine(lake: DuckDBLake, *, source: str = "stream") -> QuarantineSink:
    """A sink that appends to the lake's ``quarantined_bars``."""

    def sink(rows: pd.DataFrame, interval: Interval) -> int:
        src = str(rows["source"].iloc[0]) if "source" in rows and len(rows) else source
        return quarantine_bars(lake, rows, run_id=None, interval=interval, source=src)

    return sink


class StreamQualityGate:
    def __init__(
        self,
        checker: BarQualityChecker,
        *,
        quarantine: QuarantineSink | None,
        asset_class: AssetClassOf | None = None,
        source: str = "stream",
    ) -> None:
        self.checker = checker
        #: Where rejected bars go (``None``: they are logged and dropped).
        self.quarantine = quarantine
        self.asset_class: AssetClassOf = asset_class or (lambda _ticker: None)
        self.source = source
        self.history_bars = max(checker.config.history_bars, checker.config.min_history_bars + 1)
        self._history: dict[str, pd.DataFrame] = {}
        self.warnings = 0

    @property
    def enabled(self) -> bool:
        return self.checker.config.enabled

    def split(self, frame: pd.DataFrame, interval: Interval) -> QualitySplit:
        """Sort ``frame`` (the writer's bar columns) into clean rows, rejected
        rows and stored spikes. Changes no state: :meth:`commit` does, once
        the clean rows are written."""
        empty = frame.iloc[0:0]
        if frame.empty or not self.enabled:
            return QualitySplit(frame, empty.assign(reasons=""), empty.assign(reasons=""))
        clean_parts: list[pd.DataFrame] = []
        bad_parts: list[pd.DataFrame] = []
        stored_parts: list[pd.DataFrame] = []
        warnings = 0
        for ticker, group in frame.groupby("ticker", sort=False):
            name = str(ticker)
            history = self._history.get(name)
            batch = self.checker.check(
                group,
                interval=interval,
                history=history,
                asset_class=self.asset_class(name),
            )
            warnings += len(batch.warnings)
            mask = batch.rejected_mask.to_numpy(dtype=bool)
            clean_parts.append(cast(pd.DataFrame, group[~mask]))
            if mask.any():
                bad_parts.append(group[mask].assign(reasons=batch.reasons[mask]))
            spikes = [ts for t, ts in batch.stored_spikes if t == name]
            if spikes and history is not None:
                hit = history[pd.to_datetime(history["timestamp"]).isin(spikes)]
                stored_parts.append(hit.assign(reasons="price_spike"))
        clean = cast(pd.DataFrame, pd.concat(clean_parts)) if clean_parts else empty
        return QualitySplit(
            clean,
            pd.concat(bad_parts) if bad_parts else empty.assign(reasons=""),
            pd.concat(stored_parts) if stored_parts else empty.assign(reasons=""),
            warnings,
        )

    def to_quarantine(self, split: QualitySplit) -> pd.DataFrame:
        """The rows of ``split`` that belong in quarantine, with ``source``."""
        parts = [p for p in (split.rejected, split.stored_spikes) if not p.empty]
        if not parts:
            return split.rejected
        return pd.concat(parts, ignore_index=True).assign(source=self.source)

    def commit(self, split: QualitySplit) -> None:
        """Remember the written clean rows (and forget stored spikes) as
        context for the next batch."""
        self.warnings += split.warnings
        if not self.enabled:
            return
        spikes = split.stored_spikes
        gone = {
            (str(t), pd.Timestamp(ts))
            for t, ts in zip(spikes["ticker"], spikes["timestamp"], strict=True)
        }
        for ticker, group in split.clean.groupby("ticker", sort=False):
            name = str(ticker)
            rows = cast(pd.DataFrame, group[[c for c in _HISTORY_COLS if c in group.columns]])
            previous = self._history.get(name)
            merged = rows if previous is None else cast(pd.DataFrame, pd.concat([previous, rows]))
            self._history[name] = self._trim(merged)
        if gone:
            for name in {t for t, _ in gone}:
                hist = self._history.get(name)
                if hist is None:
                    continue
                keep = ~pd.to_datetime(hist["timestamp"]).isin([ts for t, ts in gone if t == name])
                self._history[name] = cast(pd.DataFrame, hist[keep.to_numpy()])

    def _trim(self, frame: pd.DataFrame) -> pd.DataFrame:
        frame = frame.assign(timestamp=pd.to_datetime(frame["timestamp"]))
        frame = frame.drop_duplicates("timestamp", keep="last").sort_values("timestamp")
        return frame.tail(self.history_bars).reset_index(drop=True)
