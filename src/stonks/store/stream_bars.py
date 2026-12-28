"""Which stored bars came from the live stream and what their volume covers
(lake migration 042, REQ-LEAD-LIVE-11).

A live feed often sees one venue only, and a bar built from quotes has no
volume at all. The bar itself keeps the volume the feed saw. ``stream_bars``
holds one row per streamed bar with its coverage, so a reader knows when to
use the ticker's usual full-market volume instead
(:mod:`stonks.features.usual_volume`).

:func:`record` runs on every bar write, next to ``bar_writes.record``: a
write tagged ``stream`` adds the rows, any other writer of the same bar
removes them. A bar with no row is final. The after-close job
(``stream_final``) asks :func:`pending` which days still wait for the
vendor's final bars.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

import duckdb
import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK
from stonks.store.bar_writes import STREAM_SOURCE, WriteTag
from stonks.store.duck import registered

TABLE = "stream_bars"
#: The extra column a streamed frame may carry.
COVERAGE_COLUMN = "coverage"
#: What a streamed bar counts as when its writer did not say.
DEFAULT_COVERAGE = "venue"
_RETRIES = 5


def record(
    con: duckdb.DuckDBPyConnection, frame: pd.DataFrame, tag: WriteTag, *, own_transaction: bool
) -> None:
    """Add the rows of a streamed ``frame``, or drop the ones another writer
    just replaced."""
    intervals = frame["interval"].astype(str)
    rows = frame[intervals.str.endswith("m") | intervals.str.endswith("h")]
    if rows.empty:
        return
    keys = pd.DataFrame(
        {
            "ticker": [str(t) for t in rows["ticker"]],
            "interval": [str(i) for i in rows["interval"]],
            "timestamp": pd.to_datetime(rows["timestamp"]).to_numpy(),
        }
    )
    streamed = tag[0] == STREAM_SOURCE
    if streamed:
        given = rows.get(COVERAGE_COLUMN)
        keys["coverage"] = DEFAULT_COVERAGE if given is None else given.astype(str).to_numpy()
    if not own_transaction:
        _write(con, keys, streamed)
        return
    cur = con.cursor()
    try:
        for attempt in range(_RETRIES):
            try:
                _write(cur, keys, streamed)
                return
            except (duckdb.TransactionException, duckdb.ConstraintException):
                if attempt == _RETRIES - 1:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        cur.close()


def _write(con: duckdb.DuckDBPyConnection, keys: pd.DataFrame, streamed: bool) -> None:
    if not streamed:
        some = con.execute(
            f"SELECT 1 FROM {TABLE} WHERE ticker = ANY(?) LIMIT 1", [list(keys["ticker"].unique())]
        ).fetchone()
        if some is None:
            return
    with registered(con, "_stream_bars_in", keys):
        if streamed:
            con.execute(
                f"INSERT INTO {TABLE} SELECT DISTINCT ON (ticker, interval, timestamp)"
                " ticker, interval, timestamp, coverage, ? FROM _stream_bars_in"
                " ON CONFLICT (ticker, interval, timestamp) DO UPDATE SET"
                " coverage = EXCLUDED.coverage, written_at = EXCLUDED.written_at",
                [SYSTEM_CLOCK.now().replace(tzinfo=None)],
            )
        else:
            con.execute(
                f"DELETE FROM {TABLE} t USING _stream_bars_in i WHERE t.ticker = i.ticker"
                " AND t.interval = i.interval AND t.timestamp = i.timestamp"
            )


def final_bars_only(lake: Any, interval: Any, alias: str = "b") -> str:
    """`` AND ...``: a condition on the ``bars`` rows of ``alias`` that leaves
    out the streamed ones, for a reader who may not see the live prices
    (REQ-LEAD-LIVE-9). Empty where nothing streamed can be."""
    if not interval.is_intraday or not lake.has_stream_bars():
        return ""
    return (
        f" AND NOT EXISTS (SELECT 1 FROM {TABLE} s WHERE s.ticker = {alias}.ticker"
        f" AND s.interval = {alias}.interval AND s.timestamp = {alias}.timestamp)"
    )


def coverage(
    con: duckdb.DuckDBPyConnection, ticker: str, interval: str, start: Any, end: Any
) -> dict[datetime, str]:
    """``{bar start: coverage}`` of the streamed bars of one series inside
    ``[start, end]`` (naive UTC). A bar that is missing here is final."""
    rows = con.execute(
        f"SELECT timestamp, coverage FROM {TABLE} WHERE ticker = ? AND interval = ?"
        " AND timestamp BETWEEN ? AND ?",
        [ticker, interval, start, end],
    ).fetchall()
    return {ts: str(c) for ts, c in rows}


def pending(con: duckdb.DuckDBPyConnection, *, before: datetime) -> dict[date, list[str]]:
    """The UTC days, with their tickers, whose streamed bars wait for the
    vendor's final ones. Only bars that started before ``before``."""
    rows = con.execute(
        f"SELECT CAST(timestamp AS DATE) AS day, ticker FROM {TABLE} WHERE timestamp < ?"
        " GROUP BY ALL ORDER BY ALL",
        [before],
    ).fetchall()
    out: dict[date, list[str]] = {}
    for day, ticker in rows:
        out.setdefault(day, []).append(str(ticker))
    return out


def stamps(con: duckdb.DuckDBPyConnection, ticker: str, interval: str, day: date) -> list[datetime]:
    """The starts of the streamed bars of one series on one UTC day."""
    rows = con.execute(
        f"SELECT timestamp FROM {TABLE} WHERE ticker = ? AND interval = ?"
        " AND CAST(timestamp AS DATE) = ? ORDER BY timestamp",
        [ticker, interval, day],
    ).fetchall()
    return [r[0] for r in rows]


def forget(
    con: duckdb.DuckDBPyConnection, ticker: str, interval: str, timestamps: Iterable[datetime]
) -> None:
    """Drop the rows of bars that were removed from ``bars``."""
    wanted = list(timestamps)
    if wanted:
        con.execute(
            f"DELETE FROM {TABLE} WHERE ticker = ? AND interval = ? AND timestamp = ANY(?)",
            [ticker, interval, wanted],
        )
