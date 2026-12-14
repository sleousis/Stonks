"""S&P 500 constituents and changes from Wikipedia's "List of S&P 500
companies" page.

The page has two tables: ``constituents`` (the current members) and
``changes`` (dated additions and removals, back to the 1970s but only
complete for recent decades). The whole page shape is parsed here with the
standard library's HTML parser, and symbols map to canonical ids
(``BRK.B`` becomes ``BRK-B.US``). Nothing outside this module sees the
page's columns.

Wikipedia is community edited: treat the history as good, not perfect.
A page that no longer has the tables raises :class:`IndexSourceError`
instead of returning an empty universe.

In August 2026 Wikipedia removed the ``changes`` table from the live page
(the last revision with it is oldid 1368675864, 2026-08-10). Today's page
gives only today's members, and a universe built from that alone is
survivorship biased (P14), so a page without readable changes raises too.
Use the ``eodhd`` source for the S&P 500, or import an older revision with
``stonks universe import-index``. :func:`main` turns a saved revision into
that command's CSV::

    python -m stonks.universes.index_sources.wikipedia_sp500 page.html \
        --as-of 2026-08-10 --out sp500.csv
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, ClassVar

import requests

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.clock import today as utc_today
from stonks.logging import get_logger
from stonks.universes.base import IndexChange, IndexHistory
from stonks.universes.index_sources.base import IndexSource, IndexSourceError

PAGE_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
#: Wikipedia asks API clients to identify themselves.
_USER_AGENT = "stonks-research/0.1 (index constituents import)"
_DATE_FORMATS = ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d")

_log = get_logger("stonks.universes.index_sources.wikipedia_sp500")

_NO_CHANGES = (
    "the S&P 500 page has no {what}, so it gives only today's members and a "
    "universe built from it would be survivorship biased. Wikipedia removed the "
    "changes table in August 2026. Use the eodhd index source instead, or save an "
    "older revision of the page (oldid 1368675864 or earlier), turn it into a "
    "CSV and load it with 'stonks universe import-index sp500 FILE'."
)


class WikipediaSp500Source(IndexSource):
    source_id = "wikipedia_sp500"
    index_ids = ("sp500",)
    index_names: ClassVar[Mapping[str, str]] = {"sp500": "S&P 500"}
    priority: ClassVar[int] = 50

    def __init__(self, session: Any = None, timeout_seconds: float = 30.0) -> None:
        self._session = session or requests.Session()
        self._timeout = timeout_seconds

    def fetch(self, index_id: str) -> IndexHistory:
        if index_id not in self.index_ids:
            raise IndexSourceError(
                f"{self.source_id} serves {list(self.index_ids)}, not {index_id!r}"
            )
        try:
            response = self._session.get(
                PAGE_URL, headers={"User-Agent": _USER_AGENT}, timeout=self._timeout
            )
            response.raise_for_status()
        except Exception as exc:  # transport errors of any client
            raise IndexSourceError(f"could not fetch the S&P 500 page: {exc}") from exc
        history, dropped = parse_sp500_page(response.text, as_of=utc_today(SYSTEM_CLOCK))
        if dropped:
            _log.warning("wikipedia_sp500.rows_dropped", dropped=dropped)
        return history


def canonical_ticker(symbol: str) -> str:
    """``BRK.B`` to ``BRK-B.US`` (US listings, share class after a dash)."""
    return f"{symbol.strip().upper().replace('.', '-')}.US"


def parse_sp500_page(html: str, *, as_of: date) -> tuple[IndexHistory, int]:
    """The history on the page and the number of change rows dropped as
    unreadable."""
    tables = _tables(html)
    constituents = tables.get("constituents")
    if not constituents:
        raise IndexSourceError("the page has no constituents table: its layout changed")
    members = [canonical_ticker(r[0]) for r in constituents if r and _is_symbol(r[0])]
    if not members:
        raise IndexSourceError("the constituents table has no symbols: its layout changed")
    if "changes" not in tables:
        raise IndexSourceError(_NO_CHANGES.format(what="changes table"))
    changes: list[IndexChange] = []
    dropped = 0
    for row in tables["changes"]:
        if len(row) < 5:
            continue
        day = _parse_date(row[0])
        added, removed = row[1].strip(), row[3].strip()
        if day is None:
            dropped += 1
            continue
        if added and _is_symbol(added):
            changes.append(IndexChange(canonical_ticker(added), day, "add"))
        if removed and _is_symbol(removed):
            changes.append(IndexChange(canonical_ticker(removed), day, "remove"))
    if not changes:
        raise IndexSourceError(_NO_CHANGES.format(what="readable rows in its changes table"))
    history = IndexHistory(
        index_id="sp500",
        as_of=as_of,
        constituents=tuple(dict.fromkeys(members)),
        changes=tuple(dict.fromkeys(changes)),
        source=WikipediaSp500Source.source_id,
    )
    return history, dropped


def history_csv(history: IndexHistory) -> str:
    """``history`` as the ``date,ticker,action`` CSV that
    ``stonks universe import-index`` reads."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["date", "ticker", "action"])
    if history.as_of is not None:
        for ticker in history.constituents:
            writer.writerow([history.as_of.isoformat(), ticker, "member"])
    for change in sorted(history.changes, key=lambda c: (c.change_date, c.ticker), reverse=True):
        writer.writerow([change.change_date.isoformat(), change.ticker, change.action])
    return buf.getvalue()


def main(argv: Sequence[str] | None = None) -> int:
    """Convert a saved revision of the page into the import CSV."""
    parser = argparse.ArgumentParser(
        prog="python -m stonks.universes.index_sources.wikipedia_sp500",
        description="Turn a saved Wikipedia S&P 500 page into an import-index CSV.",
    )
    parser.add_argument("page", type=Path, help="the saved HTML of one revision")
    parser.add_argument(
        "--as-of",
        required=True,
        type=date.fromisoformat,
        help="the revision's date (YYYY-MM-DD): the day its member list was true",
    )
    parser.add_argument("--out", type=Path, help="CSV file to write (default: stdout)")
    args = parser.parse_args(argv)
    try:
        history, dropped = parse_sp500_page(args.page.read_text(encoding="utf-8"), as_of=args.as_of)
    except IndexSourceError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    text = history_csv(history)
    if args.out:
        args.out.write_text(text, encoding="utf-8", newline="")
    else:
        sys.stdout.write(text)
    sys.stderr.write(
        f"{len(history.constituents)} members, {len(history.changes)} changes, "
        f"{dropped} unreadable rows dropped\n"
    )
    return 0


_SYMBOL = re.compile(r"^[A-Za-z][A-Za-z0-9.\-]{0,9}$")


def _is_symbol(text: str) -> bool:
    return bool(_SYMBOL.match(text.strip()))


def _parse_date(text: str) -> date | None:
    cleaned = re.sub(r"\[.*?\]", "", text).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def _tables(html: str) -> dict[str, list[list[str]]]:
    parser = _TableParser()
    parser.feed(html)
    parser.close()
    return parser.tables


class _TableParser(HTMLParser):
    """Body rows (rows with at least one ``td``) of every ``table`` with an
    ``id``, as cell texts. ``rowspan`` on a ``td`` repeats the cell in the
    rows below; footnote markers (``<sup>``) are dropped."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: dict[str, list[list[str]]] = {}
        self._table: str | None = None
        self._depth = 0
        self._row: list[str] | None = None
        self._row_has_td = False
        self._cell: list[str] | None = None
        self._cell_rowspan = 1
        self._sup = 0
        #: column index -> (text, rows left) carried down by rowspan
        self._carry: dict[int, tuple[str, int]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "table":
            if self._table is None and a.get("id"):
                self._table = a["id"]
                self._depth = 1
                self.tables[self._table] = []
                self._carry = {}
            elif self._table is not None:
                self._depth += 1
            return
        if self._table is None or self._depth != 1:
            return
        if tag == "tr":
            self._row, self._row_has_td = [], False
            self._fill_carry()
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
            self._row_has_td = self._row_has_td or tag == "td"
            try:
                self._cell_rowspan = max(1, int(a.get("rowspan") or 1))
            except ValueError:
                self._cell_rowspan = 1
        elif tag == "sup":
            self._sup += 1

    def handle_endtag(self, tag: str) -> None:
        if self._table is None:
            return
        if tag == "table":
            self._depth -= 1
            if self._depth == 0:
                self._table = None
            return
        if self._depth != 1:
            return
        if tag == "sup":
            self._sup = max(0, self._sup - 1)
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            text = " ".join("".join(self._cell).split())
            if self._cell_rowspan > 1:
                self._carry[len(self._row)] = (text, self._cell_rowspan - 1)
            self._row.append(text)
            self._cell = None
            self._fill_carry()
        elif tag == "tr" and self._row is not None:
            if self._row_has_td:
                self.tables[self._table].append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None and not self._sup:
            self._cell.append(data)

    def _fill_carry(self) -> None:
        """Insert cells carried down by a rowspan at their column."""
        if self._row is None:
            return
        while len(self._row) in self._carry and self._cell is None:
            col = len(self._row)
            text, left = self._carry[col]
            if left <= 0:
                del self._carry[col]
                break
            self._row.append(text)
            if left == 1:
                del self._carry[col]
            else:
                self._carry[col] = (text, left - 1)


if __name__ == "__main__":
    raise SystemExit(main())
