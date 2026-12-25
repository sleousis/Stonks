"""The fixed sample of the load check (REQ-LEAD-HIST-10)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stonks.store.filed_facts_sample import SAMPLE_LINE_ITEMS, choose_sample
from stonks.store.lake import DuckDBLake


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    names = [f"L{i}.US" for i in range(30)] + [f"D{i}.US" for i in range(8)]
    for n, ticker in enumerate(names):
        db.con.execute(
            "INSERT INTO filed_fact_versions (ticker, issuer_cik, line_item, concept, unit,"
            " period_end, form, accession_number, filing_date, known_at, known_at_basis, value,"
            " source, natural_key) VALUES (?, '1', 'revenue', 'us-gaap:Revenues', 'USD',"
            " '2020-12-31', '10-K', 'a', '2021-02-01', '2021-02-01', 'acceptance', 1.0,"
            " 'edgar', ?)",
            [ticker, f"k{n}"],
        )
    db.upsert_instrument_profile(
        pd.DataFrame(
            [
                {
                    "id": f"D{i}.US",
                    "is_delisted": True,
                    "delisted_date": date(2015, 1, 1),
                    "cik": str(100 + i),
                }
                for i in range(8)
            ]
        )
    )
    yield db
    db.close()


def test_the_sample_mixes_active_and_delisted_and_is_stable(lake):
    first = choose_sample(lake, size=20, delisted=5)
    assert len(first.tickers) == 20
    assert len(first.delisted) == 5 and all(t.startswith("D") for t in first.delisted)
    assert first.delisted_short == 0
    assert choose_sample(lake, size=20, delisted=5) == first


def test_too_few_delisted_names_are_counted(lake):
    sample = choose_sample(lake, size=20, delisted=10)
    assert len(sample.delisted) == 8 and sample.delisted_short == 2
    assert len(sample.tickers) == 20


def test_five_line_items():
    assert len(SAMPLE_LINE_ITEMS) == 5
