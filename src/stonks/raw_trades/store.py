"""The tick store: raw trades and quotes in Parquet day folders
(REQ-LEAD-TICK-1).

Layout, one folder per UTC day::

    <root>/2026-12-21/part-20260921T143000-1a2b3c4d.parquet   from the live stream
    <root>/2026-12-21/history-AAPL.US.parquet                 a day fetched from a vendor

A fetched day is the whole day, so its trades replace the ones the stream
kept for that ticker and nothing counts twice. Quotes only come from the
stream.

:meth:`RawTradeStore.prune` removes whole days, the oldest first. It touches only
files this store writes, skips linked folders and never removes the day it is
told to keep.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import pandas as pd

from stonks.logging import get_logger
from stonks.store.duck import connect_memory, registered

_log = get_logger("stonks.raw_trades.store")

_DAY_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LIVE = "part-"
_HISTORY = "history-"
_STATUS_FILE = "status.json"

#: Columns of :meth:`RawTradeStore.trades`. ``timestamp`` is naive UTC and
#: ``seq`` orders trades that share one.
TRADE_COLUMNS = ("timestamp", "price", "size", "seq")
QUOTE_COLUMNS = ("timestamp", "bid", "ask", "bid_size", "ask_size")

_TRADE_TYPES = {"timestamp": "TIMESTAMP", "price": "DOUBLE", "size": "DOUBLE", "seq": "BIGINT"}


@dataclass(frozen=True)
class StoreUsage:
    """What the store holds now."""

    days: int = 0
    bytes: int = 0
    oldest: date | None = None
    newest: date | None = None


@dataclass(frozen=True)
class StoredDay:
    """One ticker's ticks of one day."""

    day: date
    ticker: str
    trades: int
    quotes: int
    #: The day's trades were fetched from a vendor, so they are complete.
    fetched: bool


def empty_trades() -> pd.DataFrame:
    return _typed(pd.DataFrame(columns=list(TRADE_COLUMNS)))


def _typed(trades: pd.DataFrame) -> pd.DataFrame:
    frame = pd.DataFrame(
        {
            "timestamp": pd.to_datetime(trades["timestamp"]).astype("datetime64[us]"),
            "price": trades["price"].astype(float),
            "size": trades["size"].astype(float),
            "seq": trades["seq"].fillna(0).astype("int64"),
        }
    )
    return frame.reset_index(drop=True)


def _naive(when: datetime) -> datetime:
    return when.astimezone(UTC).replace(tzinfo=None) if when.tzinfo is not None else when


def _sql_path(path: Path) -> str:
    return path.as_posix().replace("'", "''")


class RawTradeStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    # ---- what is there ----------------------------------------------------------

    def _folders(self) -> list[tuple[date, Path]]:
        """The day folders, oldest first. A linked folder is not ours."""
        try:
            entries = list(self.root.iterdir())
        except OSError:
            return []
        out: list[tuple[date, Path]] = []
        for folder in entries:
            if not _DAY_DIR.match(folder.name) or folder.is_symlink() or folder.is_junction():
                continue
            try:
                day = date.fromisoformat(folder.name)
            except ValueError:
                continue
            if folder.is_dir():
                out.append((day, folder))
        return sorted(out)

    @staticmethod
    def _files(folder: Path) -> list[Path]:
        """This store's own files in one day folder."""
        return sorted(
            f
            for f in folder.iterdir()
            if f.name.startswith((_LIVE, _HISTORY)) and f.is_file() and not f.is_symlink()
        )

    def days(self) -> list[date]:
        return [day for day, _ in self._folders()]

    def usage(self) -> StoreUsage:
        folders = self._folders()
        size = 0
        for _, folder in folders:
            try:
                size += sum(f.stat().st_size for f in self._files(folder))
            except OSError:  # a file went while it was counted
                continue
        if not folders:
            return StoreUsage()
        return StoreUsage(len(folders), size, folders[0][0], folders[-1][0])

    def fetched_days(self, ticker: str) -> set[date]:
        """The days whose trades of ``ticker`` were fetched from a vendor."""
        name = _history_name(ticker)
        return {day for day, folder in self._folders() if (folder / name).is_file()}

    def day_stamp(self, day: date) -> tuple[tuple[str, int], ...]:
        """The names and sizes of a day's files, which change when its
        contents do."""
        folder = self.root / day.isoformat()
        return tuple((f.name, f.stat().st_size) for f in self._files(folder))

    def day_contents(self, day: date) -> list[StoredDay]:
        """Trades and quotes per ticker of one stored day."""
        folder = self.root / day.isoformat()
        fetched = {
            unquote(f.stem.removeprefix(_HISTORY)): f
            for f in self._files(folder)
            if f.name.startswith(_HISTORY) and f.suffix == ".parquet"
        }
        live = self._live_counts(folder)
        out: list[StoredDay] = []
        for ticker in sorted({*fetched, *live}):
            trades, quotes = live.get(ticker, (0, 0))
            if ticker in fetched:
                trades = self._rows_in(fetched[ticker])
            out.append(StoredDay(day, ticker, trades, quotes, ticker in fetched))
        return out

    def _live_counts(self, folder: Path) -> dict[str, tuple[int, int]]:
        files = [f for f in self._files(folder) if _is_live(f)]
        if not files:
            return {}
        rows = self._query(
            files,
            "SELECT ticker, COUNT(*) FILTER (kind = 'trade') AS trades,"
            " COUNT(*) FILTER (kind = 'quote') AS quotes FROM {source} GROUP BY ticker",
            [],
        )
        return {
            str(r.ticker): (int(r.trades), int(r.quotes))  # type: ignore[arg-type]
            for r in rows.itertuples(index=False)
            if r.ticker is not None
        }

    def _rows_in(self, file: Path) -> int:
        return int(self._query([file], "SELECT COUNT(*) AS n FROM {source}", [])["n"].iloc[0])

    # ---- reading ----------------------------------------------------------------

    def trades(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        """``ticker``'s trades in ``[start, end)``, oldest first
        (:data:`TRADE_COLUMNS`)."""
        lo, hi = _naive(start), _naive(end)
        frames: list[pd.DataFrame] = []
        for folder in self._between(lo, hi):
            history = folder / _history_name(ticker)
            if history.is_file():
                files, kind = [history], ""
            else:
                files, kind = [f for f in self._files(folder) if _is_live(f)], "kind = 'trade' AND"
            if files:
                frames.append(
                    self._query(
                        files,
                        f"SELECT timestamp, price, size, seq FROM {{source}} WHERE {kind}"
                        " ticker = ? AND timestamp >= ? AND timestamp < ?",
                        [ticker, lo, hi],
                    )
                )
        if not frames:
            return empty_trades()
        found = _typed(pd.concat(frames, ignore_index=True))
        return found.sort_values(["timestamp", "seq"], kind="stable", ignore_index=True)

    def quotes(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        """``ticker``'s quotes in ``[start, end)``, oldest first
        (:data:`QUOTE_COLUMNS`)."""
        lo, hi = _naive(start), _naive(end)
        frames = [
            self._query(
                files,
                "SELECT timestamp, bid, ask, bid_size, ask_size, seq FROM {source}"
                " WHERE kind = 'quote' AND ticker = ? AND timestamp >= ? AND timestamp < ?",
                [ticker, lo, hi],
            )
            for folder in self._between(lo, hi)
            if (files := [f for f in self._files(folder) if _is_live(f)])
        ]
        if not frames:
            return pd.DataFrame(columns=list(QUOTE_COLUMNS))
        found = pd.concat(frames, ignore_index=True)
        found = found.sort_values(["timestamp", "seq"], kind="stable", ignore_index=True)
        return found[list(QUOTE_COLUMNS)]

    def _between(self, lo: datetime, hi: datetime) -> list[Path]:
        last = (hi - timedelta(microseconds=1)).date()
        return [f for day, f in self._folders() if lo.date() <= day <= last]

    @staticmethod
    def _query(files: Sequence[Path], sql: str, params: list[Any]) -> pd.DataFrame:
        names = ", ".join(f"'{_sql_path(f)}'" for f in files)
        con = connect_memory()
        try:
            con.execute("SET TimeZone = 'UTC'")
            source = f"read_parquet([{names}], union_by_name = true)"
            return con.execute(sql.format(source=source), params).df()
        finally:
            con.close()

    # ---- writing ----------------------------------------------------------------

    def save_history(self, ticker: str, day: date, trades: pd.DataFrame) -> Path:
        """Keep a vendor's whole day of ``ticker``'s trades. Written to a
        temporary file and renamed, so a reader never sees half a day."""
        folder = self.root / day.isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / _history_name(ticker)
        tmp = folder / f"{target.name}.{uuid.uuid4().hex[:8]}.tmp"
        frame = _typed(trades).assign(ticker=ticker)
        columns = ", ".join(f'CAST("{n}" AS {t}) AS "{n}"' for n, t in _TRADE_TYPES.items())
        con = connect_memory()
        try:
            con.execute("SET TimeZone = 'UTC'")
            with registered(con, "trades", frame):
                con.execute(
                    f"COPY (SELECT ticker, {columns} FROM trades ORDER BY timestamp, seq)"
                    f" TO '{_sql_path(tmp)}' (FORMAT PARQUET, COMPRESSION ZSTD)"
                )
            os.replace(tmp, target)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        finally:
            con.close()
        return target

    # ---- limits -----------------------------------------------------------------

    def prune(self, max_days: int, max_bytes: int, *, keep: date | None = None) -> list[date]:
        """Remove whole days, the oldest first, until at most ``max_days``
        days and ``max_bytes`` bytes are left. ``keep`` is never removed.
        Never raises. Returns the days removed."""
        removed: list[date] = []
        folders = self._folders()
        size = self.usage().bytes
        for day, folder in folders:
            if len(folders) - len(removed) <= max_days and size <= max_bytes:
                break
            if day == keep:
                continue
            try:
                for file in self._files(folder):
                    bytes_ = file.stat().st_size
                    file.unlink()
                    size -= bytes_
                folder.rmdir()  # only when nothing else is in it
            except OSError as exc:
                _log.warning("raw_trades.prune_failed", folder=folder.name, error=str(exc))
                continue
            removed.append(day)
        if removed:
            _log.info("raw_trades.pruned", days=[d.isoformat() for d in removed])
        return removed

    # ---- the live keeper's word on itself ------------------------------------------

    def write_status(self, status: dict[str, Any]) -> None:
        """What the live keeper is doing, for a page in another process.
        Never raises."""
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.root / f"{_STATUS_FILE}.{uuid.uuid4().hex[:8]}.tmp"
            tmp.write_text(json.dumps(status), encoding="utf-8")
            os.replace(tmp, self.root / _STATUS_FILE)
        except OSError as exc:
            _log.warning("raw_trades.status_failed", error=str(exc))

    def read_status(self) -> dict[str, Any] | None:
        try:
            found = json.loads((self.root / _STATUS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return found if isinstance(found, dict) else None


def _is_live(file: Path) -> bool:
    return file.name.startswith(_LIVE) and file.suffix == ".parquet"


def _history_name(ticker: str) -> str:
    return f"{_HISTORY}{quote(ticker, safe='')}.parquet"


def concat_trades(parts: Iterable[pd.DataFrame]) -> pd.DataFrame:
    """The parts of one day as one frame, each trade once. Windows of a
    vendor overlap by a second, so a trade is the same one when its time,
    price, size and sequence number are."""
    frames = [p for p in parts if not p.empty]
    if not frames:
        return empty_trades()
    found = _typed(pd.concat(frames, ignore_index=True)).drop_duplicates()
    return found.sort_values(["timestamp", "seq"], kind="stable", ignore_index=True)
