"""The vendor's final minutes in place of the streamed ones (REQ-LEAD-LIVE-11).

A stream sees a part of the market, so a streamed bar's volume, and at the
edges its prices, are not the day's record. Two to three hours after the US
after-hours session the vendor's REST minutes are final. The
``stream_final`` job fetches them for every day that still has streamed bars
(``stream_bars``). A final bar replaces the streamed bar of its minute by
the normal upsert, which also drops its mark.

A streamed minute that the vendor's day does not have (a trade the vendor
took back, or one that arrived over the edge of its minute) is removed, but
only between the first and the last final bar of the day. A day the vendor
sent nothing for keeps its streamed bars, and the next run asks again for
:data:`TRIES_DAYS` days.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from stonks.core.interval import Interval
from stonks.logging import get_logger
from stonks.store import stream_bars

if TYPE_CHECKING:
    from stonks.ingest.pipeline import IngestPipeline, IngestRunResult
    from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.streaming.final_bars")

INTERVAL = Interval.MIN_1
#: The vendor's minutes of a UTC day are final this long after its end.
SETTLE = timedelta(hours=3)
#: A day the vendor never answers for is given up after this many days.
TRIES_DAYS = 7


def waiting(lake: DuckDBLake, now: datetime) -> dict[str, list[date]]:
    """The days to fetch per ticker: streamed bars, and final by now."""
    today = (now.astimezone(UTC) - SETTLE).date()
    days = stream_bars.pending(lake.con, before=datetime.combine(today, datetime.min.time()))
    out: dict[str, list[date]] = {}
    for day, tickers in days.items():
        if day < today - timedelta(days=TRIES_DAYS):
            continue
        for ticker in tickers:
            out.setdefault(ticker, []).append(day)
    return out


def finalize(pipeline: IngestPipeline, lake: DuckDBLake, now: datetime) -> list[IngestRunResult]:
    """Fetch the waiting days and remove the streamed bars the vendor does
    not have. One ingest run per span of days (usually one)."""
    by_span: dict[tuple[date, date], list[str]] = {}
    todo = waiting(lake, now)
    for ticker, days in todo.items():
        by_span.setdefault((min(days), max(days)), []).append(ticker)
    results: list[IngestRunResult] = []
    for (first, last), tickers in sorted(by_span.items()):
        results.append(pipeline.run_intraday_bars(tickers, INTERVAL, first, last))
        for ticker in tickers:
            for day in todo[ticker]:
                _drop_leftovers(lake, ticker, day)
    return results


def _drop_leftovers(lake: DuckDBLake, ticker: str, day: date) -> None:
    left = stream_bars.stamps(lake.con, ticker, INTERVAL.code, day)
    if not left:
        return
    start = datetime.combine(day, datetime.min.time())
    frame = lake.get_bars(ticker, INTERVAL, start, start + timedelta(days=1))
    streamed = set(left)
    final = [
        ts
        for ts in (t.to_pydatetime() for t in frame["timestamp"])
        if ts not in streamed and ts.date() == day
    ]
    if not final:
        _log.info("stream_final.waits", ticker=ticker, day=day.isoformat(), bars=len(left))
        return
    held = _quarantined(lake, ticker, start)
    gone = [ts for ts in left if final[0] < ts < final[-1] and ts not in held]
    if not gone:
        return
    lake.bar_store.delete(ticker, INTERVAL, gone)
    stream_bars.forget(lake.con, ticker, INTERVAL.code, gone)
    _log.info("stream_final.removed", ticker=ticker, day=day.isoformat(), bars=len(gone))


def _quarantined(lake: DuckDBLake, ticker: str, start: datetime) -> set[datetime]:
    """Minutes whose final bar the quality checks refused: the streamed bar
    is the better one."""
    rows: Iterable[tuple[datetime]] = lake.con.execute(
        "SELECT DISTINCT timestamp FROM quarantined_bars WHERE ticker = ? AND interval = ?"
        " AND timestamp >= ? AND timestamp < ?",
        [ticker, INTERVAL.code, start, start + timedelta(days=1)],
    ).fetchall()
    return {r[0] for r in rows}
