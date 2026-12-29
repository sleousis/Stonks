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


def test_sweep_files_escape_formula_cells(tmp_path):
    """REQ-QUAL-SEC-18: the lab sweep's CSV escapes text cells too."""
    from stonks.app.sweep import SweepRow, write_csv

    path = tmp_path / "sweep.csv"
    write_csv(
        [SweepRow(strategy="=HYPERLINK(1)", ticker="@x", verdict="error", error="-boom")], path
    )
    (parsed,) = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))
    assert parsed["strategy"] == "'=HYPERLINK(1)"
    assert parsed["ticker"] == "'@x" and parsed["error"] == "'-boom"


def test_machine_exports_use_a_fixed_format_whatever_the_locale():
    """REQ-QUAL-I18N-4: an export is read by machines, so figures keep a dot
    decimal and no grouping, and times are ISO 8601 in UTC, never the
    person's region format."""
    from datetime import UTC, date, datetime, timedelta, timezone
    from decimal import Decimal

    from stonks.app.exports import to_csv as export_csv

    athens = timezone(timedelta(hours=2))
    body = export_csv(
        ["n", "d", "day", "at", "naive"],
        [
            [
                1234567.5,
                Decimal("1234.50"),
                date(2026, 12, 15),
                datetime(2026, 12, 15, 12, 30, tzinfo=athens),
                datetime(2026, 12, 15, 10, 30, tzinfo=UTC).replace(tzinfo=None),
            ]
        ],
    )
    row = next(csv.reader(io.StringIO(body.splitlines()[1])))
    assert row == [
        "1234567.5",
        "1234.50",
        "2026-12-15",
        "2026-12-15T10:30:00Z",
        "2026-12-15T10:30:00Z",
    ]
