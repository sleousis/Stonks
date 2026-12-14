"""Imported universe and index CSV files are size-limited and a malformed
one fails with a plain error naming the line (REQ-DATA-SEC-5)."""

from __future__ import annotations

import pytest

from stonks.universes.imports import (
    MAX_INDEX_HISTORY_CHARS,
    MAX_LIST_CSV_CHARS,
    read_import_file,
)
from stonks.universes.index_import import parse_index_history
from stonks.universes.providers.static_list import parse_list_csv


def test_a_list_csv_over_the_limit_is_refused_before_parsing():
    content = "ticker\n" + "A.US\n" * (MAX_LIST_CSV_CHARS // 5 + 1)
    with pytest.raises(ValueError, match="too large"):
        parse_list_csv(content)


def test_an_index_history_over_the_limit_is_refused():
    content = "date,ticker,action\n" + "x" * MAX_INDEX_HISTORY_CHARS
    with pytest.raises(ValueError, match="too large"):
        parse_index_history(content, "csv", index_id="toy")


def test_a_bad_date_in_a_list_csv_names_its_line():
    content = "# exported today\n\nticker,start_date,end_date\nUP.US,2020-01-01,\nOLD.US,soon,\n"
    with pytest.raises(ValueError, match=r"^line 5: .*soon.* is not a YYYY-MM-DD date"):
        parse_list_csv(content)


def test_an_end_before_the_start_names_its_line():
    content = "ticker,start_date,end_date\nUP.US,2020-01-01,2019-01-01\n"
    with pytest.raises(ValueError, match=r"^line 2: UP.US: end_date must be after start_date"):
        parse_list_csv(content)


def test_a_broken_quote_names_its_line():
    content = 'ticker\nUP.US\n"DOWN.US\n'
    with pytest.raises(ValueError, match=r"^line \d+: "):
        parse_list_csv(content)


def test_a_bad_index_row_names_its_line():
    content = "date,ticker,action\n2024-01-02,UP.US,member\n2024-01-03,DOWN.US,sell\n"
    with pytest.raises(ValueError, match=r"^line 3: action 'sell'"):
        parse_index_history(content, "csv", index_id="toy")


def test_a_formula_is_refused_naming_its_line():
    """Parsed as data only: a spreadsheet formula is not a ticker."""
    with pytest.raises(ValueError, match=r"line 3: .*not a ticker"):
        parse_list_csv("ticker\nUP.US\n=HYPERLINK(1)\n")


def test_a_file_is_checked_for_size_before_it_is_read(tmp_path):
    big = tmp_path / "big.csv"
    big.write_bytes(b"x" * 101)
    with pytest.raises(ValueError, match="too large"):
        read_import_file(big, limit=100)
    small = tmp_path / "small.csv"
    small.write_text("ticker\nUP.US\n", encoding="utf-8")
    assert read_import_file(small, limit=100) == "ticker\nUP.US\n"
    with pytest.raises(ValueError, match="not UTF-8"):
        bad = tmp_path / "bad.csv"
        bad.write_bytes(b"\xff\xfe\x00bad")
        read_import_file(bad, limit=100)
