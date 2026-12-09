"""Point-in-time S&P 500 members from the public fja05680/sp500 dataset.

The dataset (https://github.com/fja05680/sp500, MIT licence, by Farrell J.
Aultman) publishes ``S&P 500 Historical Components & Changes (Updated).csv``:
one row per change day, ``date,tickers``, where ``tickers`` is the full
member list from that day on. It starts in 1996 from the list in Andreas
Clenow's *Trading Evolved* and is kept up to date by hand from Wikipedia
and news searches. Delisted and renamed members keep the symbol they had.

This adapter turns those rows into the vendor-neutral
:class:`~stonks.universes.base.IndexHistory`: the last row is the snapshot,
and the difference between each row and the one before it gives that day's
additions and removals. Walking back from the snapshot then rebuilds every
row exactly. Symbols map like Wikipedia's (``BRK.B`` becomes ``BRK-B.US``).

It serves its own index id, ``sp500_pit``, so the ``sp500`` history from
EODHD stays as it is. :func:`main` turns a saved copy into the import CSV::

    python -m stonks.universes.index_sources.fja05680_sp500 components.csv \
        --since 2010-01-01 --out sp500_pit.csv
"""

from __future__ import annotations

import argparse
import csv
import io
import sys
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, ClassVar

import requests

from stonks.universes.base import IndexChange, IndexHistory
from stonks.universes.index_sources.base import IndexSource, IndexSourceError
from stonks.universes.index_sources.wikipedia_sp500 import canonical_ticker, history_csv

INDEX_ID = "sp500_pit"
SOURCE_ID = "fja05680_sp500"
CSV_URL = (
    "https://raw.githubusercontent.com/fja05680/sp500/master/"
    "S%26P%20500%20Historical%20Components%20%26%20Changes%20(Updated).csv"
)
#: The first change day a fetch keeps. Earlier rows only seed the members
#: on that day. The dataset's author trusts it fully from 2001 on.
DEFAULT_SINCE = date(2010, 1, 1)


class Fja05680Sp500Source(IndexSource):
    source_id = SOURCE_ID
    index_ids = (INDEX_ID,)
    index_names: ClassVar[Mapping[str, str]] = {INDEX_ID: "Point-in-time S&P 500 (fja05680)"}
    priority: ClassVar[int] = 60

    def __init__(
        self,
        session: Any = None,
        timeout_seconds: float = 60.0,
        since: date | None = DEFAULT_SINCE,
    ) -> None:
        self._session = session or requests.Session()
        self._timeout = timeout_seconds
        self._since = since

    def fetch(self, index_id: str) -> IndexHistory:
        if index_id not in self.index_ids:
            raise IndexSourceError(
                f"{self.source_id} serves {list(self.index_ids)}, not {index_id!r}"
            )
        try:
            response = self._session.get(CSV_URL, timeout=self._timeout)
            response.raise_for_status()
            text = response.text
        except Exception as exc:  # transport errors of any client
            raise IndexSourceError(f"could not fetch the fja05680 S&P 500 file: {exc}") from exc
        return parse_snapshots(text, since=self._since)


def parse_snapshots(content: str, *, since: date | None = DEFAULT_SINCE) -> IndexHistory:
    """The history in a ``date,tickers`` file. Only changes on or after
    ``since`` are kept (all of them when ``None``)."""
    rows = _rows(content)
    changes: list[IndexChange] = []
    for (_, before), (day, after) in zip(rows, rows[1:], strict=False):
        if since is not None and day < since:
            continue
        changes.extend(IndexChange(t, day, "add") for t in sorted(after - before))
        changes.extend(IndexChange(t, day, "remove") for t in sorted(before - after))
    if not changes:
        raise IndexSourceError(
            "the fja05680 file has no changes in range, so it gives only one member list "
            "and a universe built from it would be survivorship biased"
        )
    as_of, members = rows[-1]
    return IndexHistory(
        index_id=INDEX_ID,
        as_of=as_of,
        constituents=tuple(sorted(members)),
        changes=tuple(changes),
        source=SOURCE_ID,
    )


def _rows(content: str) -> list[tuple[date, frozenset[str]]]:
    reader = csv.DictReader(io.StringIO(content))
    fields = [f.strip().lower() for f in reader.fieldnames or []]
    if "date" not in fields or "tickers" not in fields:
        raise IndexSourceError(
            "the fja05680 file needs date and tickers columns: its layout changed"
        )
    by_day: dict[date, frozenset[str]] = {}
    for n, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "") for k, v in raw.items()}
        try:
            day = date.fromisoformat(row["date"].strip())
        except ValueError:
            raise IndexSourceError(f"line {n}: {row['date']!r} is not a YYYY-MM-DD date") from None
        members = frozenset(canonical_ticker(s) for s in row["tickers"].split(",") if s.strip())
        if not members:
            raise IndexSourceError(f"line {n}: no tickers on {day}")
        by_day[day] = members
    if not by_day:
        raise IndexSourceError("the fja05680 file has no rows")
    return sorted(by_day.items())


def main(argv: Sequence[str] | None = None) -> int:
    """Convert a saved copy of the dataset into the import CSV."""
    parser = argparse.ArgumentParser(
        prog="python -m stonks.universes.index_sources.fja05680_sp500",
        description="Turn the fja05680 S&P 500 components file into an import-index CSV.",
    )
    parser.add_argument("file", type=Path, help="the saved date,tickers CSV")
    parser.add_argument(
        "--since",
        type=date.fromisoformat,
        default=DEFAULT_SINCE,
        help="first change day to keep (YYYY-MM-DD, default 2010-01-01)",
    )
    parser.add_argument("--out", type=Path, help="CSV file to write (default: stdout)")
    args = parser.parse_args(argv)
    try:
        history = parse_snapshots(args.file.read_text(encoding="utf-8"), since=args.since)
    except IndexSourceError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    text = history_csv(history)
    if args.out:
        args.out.write_text(text, encoding="utf-8", newline="")
    else:
        sys.stdout.write(text)
    sys.stderr.write(
        f"{len(history.constituents)} members on {history.as_of}, "
        f"{len(history.changes)} changes since {args.since}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
