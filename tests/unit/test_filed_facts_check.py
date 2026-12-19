"""The load check of filed figures against the SEC's own financial statement
data sets (REQ-LEAD-HIST-10): stored values within 0.5% of the data set's
value for the same filing, element, unit and period, a 99% gate, and the
misses listed. Hermetic: a small data set written in the SEC's tab
separated layout."""

from __future__ import annotations

import zipfile
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stonks.ingest.sources.sec_data_sets import read_financial_statement_data_set
from stonks.store.filed_facts_check import check_filed_facts, nearest_month_end

SUB = "adsh\tcik\tname\tform\tperiod\tfiled\n" + "\n".join(
    [
        "0000320193-26-000013\t320193\tAPPLE INC\t10-Q\t20260331\t20260501",
        "0000320193-26-000020\t320193\tAPPLE INC\t10-Q\t20260630\t20260731",
    ]
)
# the 2024+ layout carries a segments column, and dimensional rows fill it
NUM = "adsh\ttag\tversion\tddate\tqtrs\tuom\tsegments\tcoreg\tvalue\tfootnote\n" + "\n".join(
    [
        "0000320193-26-000013\tNetIncomeLoss\tus-gaap/2025\t20260331\t1\tUSD\t\t\t24780000000\t",
        "0000320193-26-000013\tAssets\tus-gaap/2025\t20250930\t0\tUSD\t\t\t359241000000\t",
        "0000320193-26-000020\tRevenueFromContractWithCustomerExcludingAssessedTax"
        "\tus-gaap/2025\t20260630\t1\tUSD\t\t\t94036000000\t",
        "0000320193-26-000020\tRevenueFromContractWithCustomerExcludingAssessedTax"
        "\tus-gaap/2025\t20260630\t1\tUSD\tProductOrService=iPhone;\t\t46000000000\t",
        "0000320193-26-000020\tEarningsPerShareDiluted\tus-gaap/2025\t20260630\t1\tUSD/shares"
        "\t\t\t1.50\t",
        "0000320193-26-000020\tCustomTag\t0000320193-26-000020\t20260630\t1\tUSD\t\t\t1\t",
    ]
)


def _stored(**over) -> dict:
    row = {
        "ticker": "AAPL.US",
        "issuer_cik": "0000320193",
        "unit": "USD",
        "form": "10-Q",
        "filing_date": date(2026, 7, 31),
        "known_at": datetime(2026, 8, 1),
        "known_at_basis": "filing_date",
    }
    row.update(over)
    return row


STORED = pd.DataFrame(
    [
        _stored(
            line_item="net_income",
            concept="us-gaap:NetIncomeLoss",
            period_start=date(2025, 12, 28),
            period_end=date(2026, 3, 28),
            accession_number="0000320193-26-000013",
            value=24780000000.0,
        ),
        _stored(
            line_item="total_assets",
            concept="us-gaap:Assets",
            period_start=None,
            period_end=date(2025, 9, 27),
            accession_number="0000320193-26-000013",
            value=359241000000.0 * 1.004,  # inside 0.5%
        ),
        _stored(
            line_item="revenue",
            concept="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
            period_start=date(2026, 3, 29),
            period_end=date(2026, 6, 27),
            accession_number="0000320193-26-000020",
            value=94036000000.0,
        ),
        _stored(
            line_item="eps_diluted",
            concept="us-gaap:EarningsPerShareDiluted",
            unit="USD/shares",
            period_start=date(2026, 3, 29),
            period_end=date(2026, 6, 27),
            accession_number="0000320193-26-000020",
            value=1.57,  # the data set says 1.50: a miss
        ),
        _stored(
            line_item="total_liabilities",
            concept="us-gaap:Liabilities",
            period_start=None,
            period_end=date(2026, 6, 27),
            accession_number="0000320193-26-000020",
            value=1.0,  # not in the data set: a miss
        ),
        _stored(
            line_item="revenue",
            concept="us-gaap:Revenues",
            period_start=date(2024, 9, 29),
            period_end=date(2025, 9, 27),
            accession_number="0000320193-25-000079",
            value=1.0,  # its filing is not in this data set: out of scope
        ),
    ]
)


@pytest.fixture
def data_set(tmp_path: Path) -> Path:
    path = tmp_path / "2026q3.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("sub.txt", SUB)
        archive.writestr("num.txt", NUM)
    return path


def test_the_data_set_reads_into_domain_columns(data_set: Path) -> None:
    ds = read_financial_statement_data_set(data_set)
    assert ds.filings == frozenset({"0000320193-26-000013", "0000320193-26-000020"})
    figures = ds.figures
    assert set(figures.columns) >= {"accession_number", "concept", "unit", "period_end"}
    # dimensional rows and company-specific elements are left out
    assert len(figures) == 4
    assert "us-gaap:NetIncomeLoss" in set(figures["concept"])
    assert not figures["concept"].str.contains("CustomTag").any()


def test_a_folder_holding_the_files_reads_too(tmp_path: Path) -> None:
    (tmp_path / "sub.txt").write_text(SUB)
    (tmp_path / "num.txt").write_text(NUM)
    assert len(read_financial_statement_data_set(tmp_path).figures) == 4


def test_the_check_counts_matches_and_lists_the_misses(data_set: Path) -> None:
    result = check_filed_facts(STORED, read_financial_statement_data_set(data_set))
    assert result.compared == 5  # the 2025 10-K is not in this data set
    assert result.matched == 3
    assert result.match_rate == pytest.approx(0.6)
    assert not result.passed
    misses = result.misses.set_index("concept")
    assert misses.loc["us-gaap:EarningsPerShareDiluted", "reason"] == "differs"
    assert misses.loc["us-gaap:EarningsPerShareDiluted", "reference_value"] == pytest.approx(1.5)
    assert misses.loc["us-gaap:Liabilities", "reason"] == "absent"


def test_the_gate_is_99_percent_within_half_a_percent(data_set: Path) -> None:
    ds = read_financial_statement_data_set(data_set)
    good = STORED.iloc[:3]
    assert check_filed_facts(good, ds).passed
    off = good.assign(value=good["value"] * 1.006)
    assert check_filed_facts(off, ds).matched == 0
    assert check_filed_facts(good, ds, min_match_rate=1.0).passed


def test_nothing_in_scope_does_not_pass(data_set: Path) -> None:
    result = check_filed_facts(STORED.iloc[5:], read_financial_statement_data_set(data_set))
    assert result.compared == 0
    assert not result.passed


@pytest.mark.parametrize(
    ("day", "end"),
    [
        (date(2026, 6, 27), date(2026, 6, 30)),
        (date(2025, 9, 27), date(2025, 9, 30)),
        (date(2026, 1, 2), date(2025, 12, 31)),
        (date(2026, 3, 31), date(2026, 3, 31)),
        (date(2024, 2, 29), date(2024, 2, 29)),
    ],
)
def test_period_ends_round_to_the_nearest_month_end_like_the_data_sets(day, end) -> None:
    assert nearest_month_end(day) == end
