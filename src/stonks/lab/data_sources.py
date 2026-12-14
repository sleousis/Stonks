"""Where a lab run's data came from, for its manifest (REQ-DATA-INT-2, P46).

:func:`data_sources` names the data sources behind the bars a run reads:

- ``bars``: the sources recorded for each ticker's series, from every table
  that notes one per ticker (:data:`_SERIES_TABLES`);
- ``unrecorded``: tickers whose series no table names a source for, because
  a plain ingest notes its source on the run, not on the ticker;
- ``ingested``: per kind of ingest run, every source that has put data into
  this lake. It covers the unrecorded tickers, and the statements, macro
  series and calendars a strategy reads beside bars.

:func:`quarantined_bars` counts the bars ingest rejected inside the run's
window, so a stored result says how many days its data was missing.
"""

from __future__ import annotations

from typing import Any

from stonks.store.bar_writes import UNKNOWN_SOURCE

#: Lake tables that name a source per ``(ticker, interval)``. A lake that
#: lacks one (an older or a later schema) is read without it.
#: ``bar_series_writes`` is the per-series write record (REQ-DATA-STORE-13).
_SERIES_TABLES = ("bar_series_writes", "bar_fetch_ranges", "bar_revisions")


def data_sources(dataset: Any) -> dict[str, Any]:
    """The sources behind ``dataset``'s bars and the lake it reads (module
    doc). Raises when the lake cannot be read: the manifest catches it."""
    lake, tickers, code = dataset.lake, _tickers(dataset), dataset.interval.code
    found: dict[str, set[str]] = {}
    present = _tables(lake)
    for table in _SERIES_TABLES:
        if table not in present:
            continue
        rows = lake.sql(
            f"SELECT DISTINCT ticker, source FROM {table}"
            " WHERE ticker = ANY(?) AND interval = ? AND source IS NOT NULL AND source != ?",
            [tickers, code, UNKNOWN_SOURCE],
        )
        for ticker, source in zip(rows["ticker"], rows["source"], strict=True):
            found.setdefault(str(ticker), set()).add(str(source))
    runs = lake.sql(
        "SELECT DISTINCT kind, source FROM ingest_runs WHERE tickers_ok > 0 ORDER BY kind, source"
    )
    ingested: dict[str, list[str]] = {}
    for kind, source in zip(runs["kind"], runs["source"], strict=True):
        ingested.setdefault(str(kind), []).append(str(source))
    return {
        "bars": {t: sorted(found[t]) for t in tickers if t in found},
        "unrecorded": [t for t in tickers if t not in found],
        "ingested": ingested,
    }


def quarantined_bars(dataset: Any) -> dict[str, Any]:
    """Bars of the run's interval that ingest quarantined inside its window
    and nobody released since: the total and the count per ticker."""
    start, end = dataset.full_window
    counts = dataset.lake.quarantine_counts(_tickers(dataset), dataset.interval, start, end)
    return {"total": sum(counts.values()), "tickers": dict(sorted(counts.items()))}


def _tickers(dataset: Any) -> list[str]:
    """Every ticker whose bars the run reads: the universe, each strategy's
    reference tickers and the benchmark."""
    from stonks.lab.dataset import data_tickers

    return sorted(set(dataset.universe) | set(data_tickers(dataset)))


def _tables(lake: Any) -> set[str]:
    rows = lake.sql(
        "SELECT table_name FROM information_schema.tables"
        " WHERE table_catalog = current_database() AND table_schema = current_schema()"
    )
    return {str(t) for t in rows["table_name"]}
