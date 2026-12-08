"""History: the monitor's own SQLite file under its home folder, never under
the Stonks data folder. Samples older than ``retention_days`` are pruned,
and past ``history_max_mb`` the oldest samples go first."""

from __future__ import annotations

import contextlib
import sqlite3
import threading
from pathlib import Path

__all__ = ["HistoryStore"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    ts    REAL NOT NULL,
    key   TEXT NOT NULL,
    value REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS samples_key_ts ON samples (key, ts);
CREATE INDEX IF NOT EXISTS samples_ts ON samples (ts);
"""

#: The most points one history answer returns; longer spans are averaged
#: into buckets.
MAX_POINTS = 500


class HistoryStore:
    def __init__(self, path: Path, retention_days: float, max_mb: float) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.retention_seconds = retention_days * 86400
        self.max_bytes = int(max_mb * 1024 * 1024)
        self._lock = threading.Lock()
        self._con = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA synchronous=NORMAL")
        self._con.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._con.close()

    def write(self, ts: float, metrics: dict[str, float]) -> None:
        rows = [(ts, key, float(value)) for key, value in metrics.items() if value == value]
        if not rows:
            return
        with self._lock:
            self._con.execute("BEGIN")
            self._con.executemany("INSERT INTO samples (ts, key, value) VALUES (?, ?, ?)", rows)
            self._con.execute("COMMIT")

    def keys(self) -> list[str]:
        with self._lock:
            return [
                r[0] for r in self._con.execute("SELECT DISTINCT key FROM samples ORDER BY key")
            ]

    def series(self, key: str, since: float, until: float) -> list[tuple[float, float]]:
        """``(ts, value)`` points of ``key``, averaged into at most
        ``MAX_POINTS`` buckets."""
        span = max(until - since, 1.0)
        bucket = span / MAX_POINTS
        with self._lock:
            rows = self._con.execute(
                "SELECT MIN(ts), AVG(value) FROM samples WHERE key = ? AND ts >= ? AND ts <= ?"
                " GROUP BY CAST((ts - ?) / ? AS INTEGER) ORDER BY 1",
                (key, since, until, since, bucket),
            ).fetchall()
        return [(float(t), float(v)) for t, v in rows]

    def prune(self, now: float) -> int:
        """Drop old samples; then trim the oldest while over the size cap."""
        removed = 0
        with self._lock:
            cur = self._con.execute(
                "DELETE FROM samples WHERE ts < ?", (now - self.retention_seconds,)
            )
            removed += cur.rowcount
            self._con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            for _ in range(5):
                size = self._size()
                if size <= self.max_bytes:
                    break
                row = self._con.execute("SELECT MIN(ts), MAX(ts) FROM samples").fetchone()
                if row is None or row[0] is None:
                    break
                # Samples are spread evenly in time: cut the share that is
                # over the cap plus a margin, at least a tenth.
                share = min(max(1.0 - 0.8 * self.max_bytes / size, 0.1), 0.9)
                cut = row[0] + (row[1] - row[0]) * share
                cur = self._con.execute("DELETE FROM samples WHERE ts <= ?", (cut,))
                removed += cur.rowcount
                self._con.execute("VACUUM")
                self._con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return removed

    def _size(self) -> int:
        total = 0
        for suffix in ("", "-wal"):
            with contextlib.suppress(OSError):
                total += Path(str(self.path) + suffix).stat().st_size
        return total
