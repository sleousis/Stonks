"""The filing review (REQ-LEAD-HIST-16): a random draw of filings, some of
them later corrected, with five figures each for a person to check against
the filing documents, the tally against 148 of 150, and the share of
as-filed values that differ from the data vendor's current figures."""

from __future__ import annotations

import random
from datetime import date, datetime

import pandas as pd
import pytest

from stonks.production.filing_review import (
    draw_filings,
    filing_url,
    score_review,
    vendor_difference,
)


def _version(ticker, accession, item, end, value, *, filed, version=1, start=None):
    return {
        "ticker": ticker,
        "issuer_cik": "00" + ticker.split(".")[0][1:],
        "line_item": item,
        "concept": f"us-gaap:{item}",
        "unit": "USD",
        "period_start": start,
        "period_end": end,
        "form": "10-Q",
        "accession_number": accession,
        "filing_date": filed,
        "known_at": datetime(filed.year, filed.month, filed.day, 21),
        "value": value,
        "version": version,
    }


ITEMS = ("revenue", "net_income", "total_assets", "total_liabilities", "cash", "equity")


def _versions() -> pd.DataFrame:
    rows = []
    for f in range(12):
        ticker = f"T{f}.US"
        acc = f"0000-26-{f:06d}"
        for i, item in enumerate(ITEMS):
            rows.append(_version(ticker, acc, item, date(2025, 12, 31), 100.0 + i,
                                 filed=date(2026, 2, 1)))  # fmt: skip
        if f < 4:
            # a later filing corrects revenue: the first filing was corrected
            rows.append(_version(ticker, f"0000-26-9{f:05d}", "revenue", date(2025, 12, 31),
                                 120.0, filed=date(2026, 5, 1), version=2))  # fmt: skip
    return pd.DataFrame(rows)


def test_the_draw_takes_corrected_filings_and_five_figures_each():
    sheet = draw_filings(_versions(), filings=6, corrected=3, figures=5, rng=random.Random(1))
    assert sheet["accession_number"].nunique() == 6
    assert (sheet.groupby("accession_number").size() == 5).all()
    per_filing = sheet.groupby("accession_number")["corrected"].any()
    assert per_filing.sum() == 3
    # in a corrected filing, the corrected figure is one of the five
    for acc, group in sheet[sheet["corrected"]].groupby("accession_number"):
        assert "revenue" in set(group["line_item"]), acc
    assert sheet["document_value"].isna().all()
    assert sheet["document_url"].str.startswith("https://www.sec.gov/Archives/edgar/data/").all()


def test_the_draw_says_when_too_few_corrected_filings_exist():
    with pytest.raises(ValueError, match="corrected"):
        draw_filings(_versions(), filings=6, corrected=5, figures=5, rng=random.Random(1))


def test_a_filing_url_names_the_company_and_the_filing():
    url = filing_url("0000320193", "0000320193-26-000010")
    assert url == (
        "https://www.sec.gov/Archives/edgar/data/320193/000032019326000010/"
        "0000320193-26-000010-index.htm"
    )


def test_the_tally_passes_at_148_of_150_and_lists_each_miss():
    sheet = draw_filings(_versions(), filings=6, corrected=3, figures=5, rng=random.Random(2))
    sheet["document_value"] = sheet["value"]
    score = score_review(sheet, required=30, allowed_misses=2)
    assert (score.checked, score.matched, score.passed) == (30, 30, True)
    sheet.loc[sheet.index[:3], "document_value"] = sheet["value"].iloc[:3] * 2
    worse = score_review(sheet, required=30, allowed_misses=2)
    assert (worse.matched, worse.passed, len(worse.misses)) == (27, False, 3)
    # unfinished: a figure nobody has read yet leaves the review open
    sheet.loc[sheet.index[5], "document_value"] = None
    open_review = score_review(sheet, required=30, allowed_misses=2)
    assert open_review.checked == 29 and not open_review.passed and not open_review.complete


def test_the_vendor_share_counts_as_filed_values_the_vendor_reports_otherwise():
    versions = _versions()
    # the vendor reports the corrected revenue for T0 to T3 and the first
    # filed value elsewhere: 4 of 12 revenue values differ from as filed
    vendor = pd.DataFrame(
        [
            {"ticker": f"T{f}.US", "statement": "income_statement", "frequency": "Q",
             "period_end": date(2025, 12, 31), "line_item": "revenue",
             "value": 120.0 if f < 4 else 100.0}
            for f in range(12)
        ]
    )  # fmt: skip
    share = vendor_difference(versions, vendor)
    assert (share.compared, share.differ) == (12, 4)
    assert share.share == pytest.approx(4 / 12)


def test_the_tally_refuses_a_sheet_without_the_review_columns():
    with pytest.raises(ValueError, match="document_value"):
        score_review(pd.DataFrame({"date": [], "symbol": []}))


def test_the_score_command_refuses_bad_input_as_a_usage_error(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from stonks import cli

    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path))
    sheet = tmp_path / "sheet.csv"
    sheet.write_text("date,symbol\n", encoding="utf-8")
    runner = CliRunner()
    for args in (
        ["audit", "filing-review", "score", str(sheet), "--tickers", " , "],
        ["audit", "filing-review", "score", str(sheet)],
    ):
        result = runner.invoke(cli.app, args)
        assert result.exit_code == 2, result.output
        assert result.exception is None or isinstance(result.exception, SystemExit)
