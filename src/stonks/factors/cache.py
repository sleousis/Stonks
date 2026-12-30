"""The factor panel cache (roadmap 22.2).

A panel is keyed by a :class:`PanelKey`: a *slot* (the factor, universe,
window, interval and sampling, plus the source hash of the running code,
so a code change misses) and a *fingerprint* of the data it read
(bar checksums, corporate actions, membership spans, and any other table
the factor declares). A slot holds one panel. When the data changes the
fingerprint changes, the next read misses, and the stale panel is dropped,
so a cache hit is always the panel today's data would give.

Stores behind :class:`PanelCache`: :class:`MemoryPanelCache` (a bounded
LRU for one process) and :class:`ParquetPanelCache` (one Parquet file per
slot under a folder, safe to delete at any time). A slot carries its window
and the code's hash, so a new end date or a new release starts new files and
nothing reads the old ones again. Both stores therefore have a limit and
drop the least recently used panels over it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import threading
import time
import uuid
from abc import ABC, abstractmethod
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from stonks.code_identity import source_hash
from stonks.logging import get_logger
from stonks.store.bars import bars_relation
from stonks.store.duck import connect_memory, registered
from stonks.store.pit import PointInTimeLake

__all__ = [
    "MemoryPanelCache",
    "PanelCache",
    "PanelKey",
    "ParquetPanelCache",
    "data_fingerprint",
    "slot_of",
]

_log = get_logger("stonks.factors.cache")

#: The only files :class:`ParquetPanelCache` deletes by itself: the names it
#: writes (two digests, or a random one for a write in progress). Anything
#: else in the folder is somebody else's.
_PANEL_FILE = re.compile(r"[0-9a-f]{32}\.[0-9a-f]{32}\.parquet")
_TMP_FILE = re.compile(r"\.[0-9a-f]{32}\.tmp")
#: A write in progress takes seconds, so an older one was cut off by a crash.
_TMP_MAX_AGE_SECONDS = 86_400.0

#: Bumped when the factor SQL changes what a panel holds (2: a NaN
#: correlation and the R-squared of a flat window are empty).
ENGINE_VERSION = 2


def _digest(payload: Any) -> str:
    text = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True)
class PanelKey:
    slot: str
    fingerprint: str


def slot_of(
    token: str,
    universe: Sequence[str],
    window: tuple[Any, Any],
    interval: str,
    extra: Any = None,
) -> str:
    """The slot of a panel: everything that defines it except the data,
    plus :data:`ENGINE_VERSION` and the package's
    :func:`~stonks.code_identity.source_hash`, so a panel computed by older
    SQL or older code is never served again (P46)."""
    window_ = [str(window[0]), str(window[1])]
    return _digest([token, list(universe), window_, interval, extra, ENGINE_VERSION, source_hash()])


#: Tables with no ticker: every row may feed every name.
SHARED_TABLES = frozenset({"fx_rates"})


#: Tables a point-in-time read of a statement table also draws on: its
#: versions, and the SEC figures that take the vendor's place.
_BEHIND = {
    name: (f"{name}_versions", "filed_fact_versions")
    for name in ("income_statement", "balance_sheet", "cash_flow_statement")
}


def data_fingerprint(
    lake: Any,
    tickers: Sequence[str],
    interval: str,
    start: Any,
    end: Any,
    *,
    tables: Sequence[str] = (),
    membership: pd.DataFrame | None = None,
) -> str | None:
    """A digest of the rows a panel reads, or ``None`` when ``lake`` cannot
    run the checksum queries (a point-in-time view, a test double): then the
    panel is not cached. ``tables`` are extra lake tables with a ``ticker``
    column the factor reads (statements, share counts), or
    :data:`SHARED_TABLES`."""
    if isinstance(lake, PointInTimeLake) or not callable(getattr(lake, "sql", None)):
        return None
    sql: Callable[..., pd.DataFrame] = lake.sql
    tickers = list(tickers)
    try:
        bars = sql(
            "SELECT COUNT(*) AS n, COALESCE(SUM(hash(ticker, timestamp, open, high, low, "
            "close, adj_close, volume)), 0) AS h "
            f"FROM {bars_relation(lake, tickers, interval)} WHERE ticker = ANY(?) "
            "AND interval = ? AND timestamp BETWEEN ? AND ?",
            [tickers, interval, start, end],
        )
        parts: list[Any] = [[int(bars["n"].iloc[0]), str(bars["h"].iloc[0])]]
        if callable(getattr(lake, "get_corporate_actions", None)):
            parts.append(_frame_digest(lake.get_corporate_actions(tickers)))
        for table in dict.fromkeys(b for t in tables for b in (t, *_BEHIND.get(t, ()))):
            every = f"SELECT COUNT(*) AS n, COALESCE(SUM(hash(t)), 0) AS h FROM {table} t"
            row = (
                sql(every)
                if table in SHARED_TABLES
                else sql(f"{every} WHERE ticker = ANY(?)", [tickers])
            )
            parts.append([table, int(row["n"].iloc[0]), str(row["h"].iloc[0])])
    except Exception as exc:  # a missing table or a lake without bars
        _log.warning("factor.cache.fingerprint_failed", error=str(exc))
        return None
    if membership is not None:
        parts.append(_frame_digest(membership))
    return _digest(parts)


def _frame_digest(frame: pd.DataFrame | None) -> str:
    if frame is None or frame.empty:
        return "empty"
    text = frame.astype(str).to_csv(index=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


class PanelCache(ABC):
    """Where panels are kept between evaluations."""

    def __init__(self) -> None:
        self.hits = 0
        self.misses = 0

    def get(self, key: PanelKey) -> pd.DataFrame | None:
        """The panel for ``key``, or ``None`` (a stale panel is dropped)."""
        got = self._get(key)
        if got is None:
            self.misses += 1
        else:
            self.hits += 1
        return got

    def put(self, key: PanelKey, panel: pd.DataFrame) -> None:
        """Keep ``panel`` as the slot's only panel."""
        self._put(key, panel)

    @abstractmethod
    def _get(self, key: PanelKey) -> pd.DataFrame | None: ...

    @abstractmethod
    def _put(self, key: PanelKey, panel: pd.DataFrame) -> None: ...


class MemoryPanelCache(PanelCache):
    """A least-recently-used cache of at most ``max_panels`` panels."""

    def __init__(self, max_panels: int = 64) -> None:
        super().__init__()
        self.max_panels = max_panels
        self._items: OrderedDict[str, tuple[str, pd.DataFrame]] = OrderedDict()
        self._lock = threading.Lock()

    def _get(self, key: PanelKey) -> pd.DataFrame | None:
        with self._lock:
            item = self._items.get(key.slot)
            if item is None:
                return None
            if item[0] != key.fingerprint:
                del self._items[key.slot]  # the data changed: invalidate
                return None
            self._items.move_to_end(key.slot)
            return item[1].copy()

    def _put(self, key: PanelKey, panel: pd.DataFrame) -> None:
        with self._lock:
            self._items[key.slot] = (key.fingerprint, panel.copy())
            self._items.move_to_end(key.slot)
            while len(self._items) > self.max_panels:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)


class ParquetPanelCache(PanelCache):
    """Panels as ``<root>/<slot>.<fingerprint>.parquet``, one per slot, in
    at most ``max_bytes`` (``None``: no limit). A file's modification time is
    when it was last used."""

    def __init__(self, root: str | Path, max_bytes: int | None = None) -> None:
        super().__init__()
        self.root = Path(root)
        self.max_bytes = max_bytes

    def _files(self, slot: str) -> list[Path]:
        if not self.root.exists():
            return []
        return sorted(self.root.glob(f"{slot}.*.parquet"))

    def _get(self, key: PanelKey) -> pd.DataFrame | None:
        wanted = self.root / f"{key.slot}.{key.fingerprint}.parquet"
        for path in self._files(key.slot):
            if path != wanted:
                _unlink(path)  # the data changed: invalidate
        if not wanted.exists():
            return None
        try:
            frame = _read_parquet(wanted)
        except Exception as exc:  # a torn or foreign file: treat as a miss
            _log.warning("factor.cache.read_failed", path=str(wanted), error=str(exc))
            _unlink(wanted)
            return None
        with contextlib.suppress(OSError):  # another process removed it since
            os.utime(wanted)
        return frame

    def _put(self, key: PanelKey, panel: pd.DataFrame) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / f"{key.slot}.{key.fingerprint}.parquet"
        tmp = self.root / f".{uuid.uuid4().hex}.tmp"
        _write_parquet(panel, tmp)
        os.replace(tmp, target)
        for path in self._files(key.slot):
            if path != target:
                _unlink(path)
        self._prune(keep=target.name)

    def _prune(self, *, keep: str) -> None:
        """Delete writes a crash cut off, then the least recently used panels
        until the rest fit in ``max_bytes``. ``keep``, the panel just
        written, always stays."""
        panels: list[tuple[float, int, str]] = []
        cut_off = time.time() - _TMP_MAX_AGE_SECONDS
        # one listing with sizes and times: this runs after every write
        with os.scandir(self.root) as entries:
            for entry in entries:
                panel = _PANEL_FILE.fullmatch(entry.name) is not None
                if not panel and _TMP_FILE.fullmatch(entry.name) is None:
                    continue
                try:
                    stat = entry.stat()
                except OSError:  # another process removed it first
                    continue
                if panel:
                    panels.append((stat.st_mtime, stat.st_size, entry.name))
                elif stat.st_mtime < cut_off:
                    _unlink(self.root / entry.name)
        if self.max_bytes is None:
            return
        total = sum(size for _, size, _ in panels)
        dropped = freed = 0
        for _, size, name in sorted(panels):
            if total - freed <= self.max_bytes:
                break
            if name != keep and _unlink(self.root / name):
                dropped += 1
                freed += size
        if dropped:
            _log.info("factor.cache.pruned", panels=dropped, freed_bytes=freed)

    def __len__(self) -> int:
        return len(list(self.root.glob("*.parquet"))) if self.root.exists() else 0


_INDEX = "__timestamp__"


def _write_parquet(panel: pd.DataFrame, path: Path) -> None:
    """``panel`` (a timestamp index, ticker columns) as Parquet, via DuckDB."""
    frame = panel.copy()
    frame.columns = [str(c) for c in frame.columns]
    frame.insert(0, _INDEX, pd.DatetimeIndex(panel.index))
    frame = frame.reset_index(drop=True)
    con = connect_memory()
    try:
        target = str(path).replace("'", "''")
        with registered(con, "panel", frame):
            con.execute(f"COPY panel TO '{target}' (FORMAT PARQUET)")
    finally:
        con.close()


def _read_parquet(path: Path) -> pd.DataFrame:
    con = connect_memory()
    try:
        frame = con.execute("SELECT * FROM read_parquet(?)", [str(path)]).fetchdf()
    finally:
        con.close()
    index = pd.DatetimeIndex(pd.to_datetime(frame.pop(_INDEX)), name="timestamp")
    frame.index = index
    return frame.astype(float)


def _unlink(path: Path) -> bool:
    """Delete ``path``. ``False`` when it cannot be (another process has it
    open or removed it first)."""
    try:
        path.unlink()
    except OSError:
        return False
    return True
