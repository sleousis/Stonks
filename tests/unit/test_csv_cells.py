"""REQ-API-LIST-10: a CSV cell a spreadsheet would run as a formula is
escaped with a leading quote, at one shared helper used by every export
(portfolio files, audit log, tax files). Plain numbers stay numbers."""

from __future__ import annotations

import csv
import io

import pytest

from stonks.core.csv_cells import escape_formula
from stonks.tax import GAINS_COLUMNS, to_csv


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("=1+1", "'=1+1"),
        ("+SUM(A1)", "'+SUM(A1)"),
        ("-2+3", "'-2+3"),
        ("@cmd", "'@cmd"),
        ("\tTAB", "'\tTAB"),
        ("\rCR", "'\rCR"),
        ('=HYPERLINK("http://x")', '\'=HYPERLINK("http://x")'),
        ("-12.50", "-12.50"),
        ("+3", "+3"),
        ("-1e-05", "-1e-05"),
        ("AAPL.US", "AAPL.US"),
        ("", ""),
        (-2.5, -2.5),
        (None, None),
    ],
)
def test_escape_formula(raw, expected):
    assert escape_formula(raw) == expected


def test_tax_files_escape_formula_cells_and_keep_negative_amounts():
    row = dict.fromkeys(GAINS_COLUMNS, "")
    row.update({"ticker": "=cmd|' /C calc'!A0", "gain": "-12.50", "lot_kind": "@x"})
    (parsed,) = list(csv.DictReader(io.StringIO(to_csv(GAINS_COLUMNS, [row]))))
    assert parsed["ticker"] == "'=cmd|' /C calc'!A0"
    assert parsed["gain"] == "-12.50"
    assert parsed["lot_kind"] == "'@x"
