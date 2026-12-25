"""Tax files say what they are (REQ-BOOKS-TAX-12, REQ-QUAL-COMP-8), which
jurisdictions are supported (REQ-QUAL-I18N-7), and mark and count the rows
with a missing price or FX rate (REQ-BOOKS-TAX-23). The notes sit above the
header as rows whose one cell starts with ``#``."""

from __future__ import annotations

import csv
import io
from datetime import date

from stonks.fx import FxRates
from stonks.tax import (
    DIVIDEND_COLUMNS,
    GAINS_COLUMNS,
    OPEN_LOT_COLUMNS,
    Disposal,
    DividendEvent,
    TaxSettings,
    dividend_rows,
    file_notes,
    gains_rows,
    open_lot_rows,
    open_lots,
    to_csv,
)
from stonks.tax.export import ESTIMATE_NOTICE, supported_notice
from stonks.tax.lots import CostPart, TaxFill
from stonks.tax.regimes import regime, registered_regimes

FX = FxRates([("EUR", "USD", date(2024, 1, 1), 1.10)])


def split(text: str) -> tuple[list[str], list[dict[str, str]]]:
    """The note lines and the table under them."""
    lines = list(csv.reader(io.StringIO(text)))
    notes = [row[0] for row in lines if row and row[0].startswith("#")]
    table = [row for row in lines if not (row and row[0].startswith("#"))]
    header, *body = table
    return notes, [dict(zip(header, row, strict=True)) for row in body]


def disposal(**kw) -> Disposal:
    base = {
        "ticker": "SAP.XETRA",
        "kind": "long",
        "quantity": 10.0,
        "acquired": date(2024, 2, 1),
        "disposed": date(2024, 7, 1),
        "proceeds": 1500.0,
        "cost_basis": 1000.0,
        "wash_sale_disallowed": 0.0,
        "currency": "EUR",
        "open_fill_id": 1,
        "close_fill_id": 2,
    }
    base.update(kw)
    return Disposal(**base)  # type: ignore[arg-type]


def test_every_column_set_has_the_gap_and_the_stale_rate_column():
    for columns in (GAINS_COLUMNS, DIVIDEND_COLUMNS, OPEN_LOT_COLUMNS):
        assert "gap" in columns and columns[-1] == "stale_rate"


def test_a_row_without_an_fx_rate_is_marked_and_counted_never_guessed():
    rows = gains_rows([disposal(), disposal(currency="CHF", ticker="NESN.SW")], 2024, "USD", FX)
    ok, missing = rows
    assert ok["gap"] == ""
    assert missing["gain_base"] == "" and missing["proceeds_base"] == ""
    assert missing["gap"] == "no FX rate from CHF to USD on 2024-02-01"
    notes = file_notes("gains", TaxSettings("us"), "USD", rows, period="tax year 2024")
    assert any("1 row has a missing amount" in n for n in notes)
    assert any("never guessed" in n for n in notes)


def test_the_count_is_zero_when_nothing_is_missing():
    rows = gains_rows([disposal()], 2024, "USD", FX)
    notes = file_notes("gains", TaxSettings("us"), "USD", rows, period="tax year 2024")
    assert any("0 rows have a missing amount" in n for n in notes)


def test_a_dividend_without_a_rate_is_marked():
    events = [DividendEvent("NESN.SW", date(2024, 6, 15), 2.0, 10.0, 15.0, "CHF")]
    (row,) = dividend_rows(events, 2024, "USD", FX)
    assert row["net_base"] == "" and row["gap"] == "no FX rate from CHF to USD on 2024-06-15"


def test_an_open_lot_without_a_price_is_marked():
    fills = [
        TaxFill(1, "SAP.XETRA", "buy", 10, 100.0, 0.0, _at(2024, 2, 1), "EUR"),
        TaxFill(2, "NOPX.US", "buy", 5, 10.0, 0.0, _at(2024, 2, 1), "USD"),
    ]
    lots = open_lots(fills, date(2024, 9, 30), TaxSettings("us"))
    rows = open_lot_rows(
        lots, date(2024, 9, 30), "USD", FX, {"SAP.XETRA": (date(2024, 9, 30), 120.0)}
    )
    by = {r["ticker"]: r for r in rows}
    assert by["SAP.XETRA"]["gap"] == ""
    assert by["NOPX.US"]["gap"] == "no price on or before 2024-09-30"
    assert by["NOPX.US"]["market_value"] == ""


def test_notes_say_estimate_not_filing_and_name_the_rules():
    settings = TaxSettings("us", lot_method="specific", wash_sales=True)
    text = to_csv(
        GAINS_COLUMNS,
        gains_rows([disposal()], 2024, "USD", FX),
        notes=file_notes("gains", settings, "USD", [], period="tax year 2024"),
    )
    notes, rows = split(text)
    assert notes[0].startswith("# ") and ESTIMATE_NOTICE in notes[0]
    assert "not a tax filing" in ESTIMATE_NOTICE and "not tax advice" in ESTIMATE_NOTICE
    rules = next(n for n in notes if n.startswith("# Rules"))
    assert "United States (us)" in rules
    assert "specific lots" in rules and "wash sales on" in rules
    assert "USD" in rules and "tax year 2024" in rules
    assert len(rows) == 1 and rows[0]["gain"] == "500.00"


def test_notes_name_the_cyprus_exemption_and_the_eu_coverage():
    cy = file_notes("gains", TaxSettings("cy"), "EUR", [], period="tax year 2024")
    assert any(regime("cy").exemption in n for n in cy)
    eu = file_notes("dividends", TaxSettings("eu"), "EUR", [], period="tax year 2024")
    assert any("member state" in n for n in eu)
    assert not any("wash sales" in n for n in eu)


def test_supported_notice_lists_every_registered_jurisdiction_and_says_others_are_not():
    text = supported_notice()
    for r in registered_regimes():
        assert f"({r.jurisdiction})" in text and r.name in text
    assert "not supported" in text
    notes = file_notes("open_lots", TaxSettings("uk"), "GBP", [], period="open on 2024-09-30")
    assert any(text in n for n in notes)
    assert any("section 104" in n for n in notes)


def test_uk_notes_name_share_matching_and_not_the_lot_method():
    settings = TaxSettings("uk", lot_method="specific")
    for kind in ("gains", "open_lots"):
        text = " ".join(file_notes(kind, settings, "GBP", [], period="tax year 2024"))
        assert regime("uk").matching_rule in text
        assert "specific lots" not in text and "Short term" not in text
        assert "annual exempt amount is not applied" in text


def test_a_pooled_cost_names_the_purchase_day_without_a_rate():
    parts = (CostPart(date(2024, 2, 1), "EUR", 500.0), CostPart(date(2024, 3, 1), "CHF", 500.0))
    (row,) = gains_rows([disposal(matching="section_104", cost_parts=parts)], 2024, "USD", FX)
    assert row["cost_basis_base"] == ""
    assert row["gap"] == "no FX rate from CHF to USD on 2024-03-01"


def test_every_regime_has_a_name_and_says_what_it_covers():
    for r in registered_regimes():
        assert r.name and r.coverage


def test_notes_are_not_escaped_as_formulas_and_cells_still_are():
    rows = gains_rows([disposal(ticker="=HYPERLINK(1)")], 2024, "USD", FX)
    text = to_csv(GAINS_COLUMNS, rows, notes=["# a note"])
    assert text.splitlines()[0] == "# a note"
    _, parsed = split(text)
    assert parsed[0]["ticker"] == "'=HYPERLINK(1)"


def _at(y: int, m: int, d: int):
    from datetime import UTC, datetime

    return datetime(y, m, d, 15, tzinfo=UTC)
