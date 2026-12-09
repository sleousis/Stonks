"""The fja05680/sp500 point-in-time S&P 500 adapter: snapshot rows turned
into a snapshot plus dated changes. No network."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from stonks.universes import IndexChange, build_index_source, index_source_ids
from stonks.universes.index_import import parse_index_history
from stonks.universes.index_sources.base import IndexSourceError
from stonks.universes.index_sources.fja05680_sp500 import (
    INDEX_ID,
    Fja05680Sp500Source,
    main,
    parse_snapshots,
)
from stonks.universes.index_sources.wikipedia_sp500 import history_csv
from stonks.universes.providers.index import spans_from_index_history

SNAPSHOTS = """date,tickers
2009-06-01,"AAA,BBB,OLD"
2009-12-15,"AAA,BBB,OLD,BRK.B"
2010-03-01,"AAA,BBB,BRK.B,NEW"
2012-05-10,"BBB,BRK.B,NEW,AAA"
2014-07-01,"BBB,BRK.B,NEW,CCC"
"""


def _members(spans, day: date) -> set[str]:
    return {
        s.ticker for s in spans if s.start_date <= day and (s.end_date is None or day < s.end_date)
    }


def test_last_row_is_the_snapshot_and_diffs_are_changes():
    history = parse_snapshots(SNAPSHOTS, since=date(2010, 1, 1))
    assert history.index_id == INDEX_ID == "sp500_pit"
    assert history.source == "fja05680_sp500"
    assert history.as_of == date(2014, 7, 1)
    assert set(history.constituents) == {"BBB.US", "BRK-B.US", "NEW.US", "CCC.US"}
    assert set(history.changes) == {
        IndexChange("OLD.US", date(2010, 3, 1), "remove"),
        IndexChange("NEW.US", date(2010, 3, 1), "add"),
        IndexChange("AAA.US", date(2014, 7, 1), "remove"),
        IndexChange("CCC.US", date(2014, 7, 1), "add"),
    }


def test_changes_before_since_are_left_out():
    history = parse_snapshots(SNAPSHOTS, since=date(2010, 1, 1))
    assert all(c.change_date >= date(2010, 1, 1) for c in history.changes)
    everything = parse_snapshots(SNAPSHOTS, since=None)
    assert IndexChange("BRK-B.US", date(2009, 12, 15), "add") in everything.changes


def test_walking_back_rebuilds_every_snapshot_after_since():
    history = parse_snapshots(SNAPSHOTS, since=date(2010, 1, 1))
    spans, warnings = spans_from_index_history(history, date(2010, 1, 1))
    assert warnings == []
    assert _members(spans, date(2010, 1, 1)) == {"AAA.US", "BBB.US", "OLD.US", "BRK-B.US"}
    assert _members(spans, date(2011, 1, 1)) == {"AAA.US", "BBB.US", "BRK-B.US", "NEW.US"}
    assert _members(spans, date(2014, 6, 30)) == {"AAA.US", "BBB.US", "BRK-B.US", "NEW.US"}
    assert _members(spans, date(2015, 1, 1)) == {"BBB.US", "BRK-B.US", "NEW.US", "CCC.US"}


def test_rows_out_of_order_are_sorted():
    lines = SNAPSHOTS.strip().splitlines()
    shuffled = "\n".join([lines[0], *reversed(lines[1:])]) + "\n"
    assert parse_snapshots(shuffled, since=date(2010, 1, 1)) == parse_snapshots(
        SNAPSHOTS, since=date(2010, 1, 1)
    )


def test_csv_round_trips_through_the_import_parser():
    history = parse_snapshots(SNAPSHOTS, since=date(2010, 1, 1))
    imported = parse_index_history(history_csv(history), "csv", index_id=INDEX_ID)
    assert imported.as_of == history.as_of
    assert set(imported.constituents) == set(history.constituents)
    assert set(imported.changes) == set(history.changes)


@pytest.mark.parametrize(
    "content",
    [
        "",
        'date,members\n2020-01-01,"A,B"\n',
        "date,tickers\n",
        'date,tickers\nnot-a-date,"A,B"\n',
        'date,tickers\n2020-01-01,""\n',
    ],
)
def test_bad_files_fail_loudly(content):
    with pytest.raises(IndexSourceError):
        parse_snapshots(content, since=None)


def test_a_since_after_the_last_row_has_no_changes_and_fails():
    with pytest.raises(IndexSourceError):
        parse_snapshots(SNAPSHOTS, since=date(2020, 1, 1))


def test_source_is_registered_for_sp500_pit_only():
    assert "fja05680_sp500" in index_source_ids()
    assert Fja05680Sp500Source.index_ids == ("sp500_pit",)
    with pytest.raises(IndexSourceError):
        Fja05680Sp500Source(session=_Session(SNAPSHOTS)).fetch("sp500")


def test_fetch_reads_the_published_csv():
    session = _Session(SNAPSHOTS)
    source = build_index_source("fja05680_sp500", session=session)
    history = source.fetch("sp500_pit")
    assert session.urls and session.urls[0].startswith("https://raw.githubusercontent.com/")
    assert history.as_of == date(2014, 7, 1)
    assert history.changes


def test_fetch_errors_become_index_source_errors():
    with pytest.raises(IndexSourceError):
        Fja05680Sp500Source(session=_Session(None)).fetch("sp500_pit")


def test_main_writes_the_import_csv(tmp_path: Path):
    src = tmp_path / "snapshots.csv"
    src.write_text(SNAPSHOTS, encoding="utf-8")
    out = tmp_path / "history.csv"
    assert main([str(src), "--since", "2010-01-01", "--out", str(out)]) == 0
    imported = parse_index_history(out.read_text(encoding="utf-8"), "csv", index_id=INDEX_ID)
    assert imported.as_of == date(2014, 7, 1)
    assert len(imported.changes) == 4


class _Response:
    def __init__(self, text: str | None) -> None:
        self._text = text

    @property
    def text(self) -> str:
        assert self._text is not None
        return self._text

    def raise_for_status(self) -> None:
        if self._text is None:
            raise RuntimeError("HTTP 404")


class _Session:
    def __init__(self, text: str | None) -> None:
        self._text = text
        self.urls: list[str] = []

    def get(self, url: str, **_: object) -> _Response:
        self.urls.append(url)
        return _Response(self._text)
