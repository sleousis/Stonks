"""The SEC overlay as arrays gives what the overlay on frames gives.

:mod:`stonks.store.statement_sources` holds the rules (REQ-LEAD-HIST-12).
:mod:`stonks.store.filed_series` runs them for many decisions of one company
(REQ-FLOW-LIVE-13). Each case here is one decision on filings that disagree
on purpose: two elements for a line item, two units, two filers, period ends
that lie close together, amendments and figures with no number."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.store.filed_series import CADENCES, FiledStatement, read_filed
from stonks.store.lake import STATEMENT_COLUMNS, DuckDBLake
from stonks.store.statement_sources import overlay_sec_figures, sec_figures

TICKER = "AAA.US"
LOGIC = {
    "income_statement": [
        ("revenue", "us-gaap:Revenues"),
        ("revenue", "us-gaap:SalesRevenueNet"),
        ("net_income", "us-gaap:NetIncomeLoss"),
        ("research_development", "us-gaap:ResearchAndDevelopmentExpense"),
    ],
    "balance_sheet": [
        ("total_assets", "us-gaap:Assets"),
        ("common_stock_shares_outstanding", "us-gaap:CommonStockSharesOutstanding"),
    ],
    "cash_flow_statement": [
        ("operating_cash_flow", "us-gaap:NetCashProvidedByUsedInOperatingActivities"),
        (
            "operating_cash_flow",
            "us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
        ),
        ("capital_expenditures", "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment"),
    ],
}


def _facts(rng: np.random.Generator, count: int = 160) -> pd.DataFrame:
    """Random versions of a few figures around the same few period ends."""
    every = [pair for pairs in LOGIC.values() for pair in pairs]
    flows = {i for t, pairs in LOGIC.items() if t != "balance_sheet" for i, _ in pairs}
    quarters = [d.date() for d in pd.date_range("2021-03-31", periods=6, freq="QE")]
    rows = []
    for n in range(count):
        item, concept = every[int(rng.integers(len(every)))]
        end = quarters[int(rng.integers(6))] + timedelta(days=int(rng.integers(-9, 10)))
        filed = end + timedelta(days=int(rng.integers(5, 400)))
        days = int(rng.choice([70, 91, 110, 111, 182, 299, 300, 364, 400]))
        by_day = bool(rng.random() < 0.3)
        at = datetime.combine(filed, datetime.min.time())
        rows.append(
            {
                "ticker": TICKER,
                "issuer_cik": str(rng.choice(["1", "2"], p=[0.9, 0.1])),
                "line_item": item,
                "concept": concept,
                "unit": str(rng.choice(["USD", "shares", "EUR"], p=[0.8, 0.1, 0.1])),
                "period_start": end - timedelta(days=days - 1) if item in flows else None,
                "period_end": end,
                "form": str(rng.choice(["10-Q", "10-K", "10-K/A", "8-K", "20-f"])),
                "accession_number": f"{int(rng.integers(40)):04d}-{n % 3}",
                "filing_date": filed,
                "known_at": at + (timedelta(days=1) if by_day else timedelta(hours=16)),
                "known_at_basis": "filing_date" if by_day else "acceptance",
                "value": float("nan") if rng.random() < 0.05 else float(rng.normal(0, 100)),
            }
        )
    # the lake hands them out oldest known first
    order = ["known_at", "accession_number", "concept", "period_end"]
    return pd.DataFrame(rows).sort_values(order, kind="stable").reset_index(drop=True)


def _stored(rng: np.random.Generator) -> pd.DataFrame:
    """The same as the lake takes them: each with a number."""
    return _facts(rng).dropna(subset=["value"]).assign(source="edgar")


def _vendor(rng: np.random.Generator, table: str) -> pd.DataFrame:
    """The vendor's rows a decision reads, oldest period first."""
    kept = [
        (d.date() + timedelta(days=int(rng.integers(-3, 4))), f)
        for d in pd.date_range("2021-03-31", periods=6, freq="QE")
        for f in CADENCES
        if rng.random() < 0.5
    ]
    names = dict.fromkeys(i for i, _ in LOGIC[table])
    rows = pd.DataFrame(
        [
            {
                "ticker": TICKER,
                "period_end": end,
                "frequency": frequency,
                "filing_date": end + timedelta(days=30),
                "available_date": end + timedelta(days=31),
                **{n: np.nan if rng.random() < 0.3 else float(rng.normal()) for n in names},
                "source": 1.0,  # a figure the SEC has none of
            }
            for end, frequency in kept
        ],
        columns=[
            *("ticker", "period_end", "frequency", "filing_date", "available_date"),
            *names,
            "source",
        ],
    )
    return rows.sort_values(["period_end", "frequency"], kind="stable").reset_index(drop=True)


@pytest.mark.parametrize("table", sorted(LOGIC))
@pytest.mark.parametrize("seed", range(12))
def test_one_decision_reads_the_same_either_way(table: str, seed: int) -> None:
    rng = np.random.default_rng([seed, len(table)])
    facts, vendor = _facts(rng), _vendor(rng, table)
    items = list(dict.fromkeys(i for i, _ in LOGIC[table]))
    filed = FiledStatement.of(facts, table, items)
    placed = added = 0
    for day in pd.date_range("2021-04-01", "2023-06-01", freq="17D"):
        reach = day.to_pydatetime() + timedelta(hours=float(rng.integers(0, 24)))
        by_day = facts["known_at_basis"] == "filing_date"
        midnight = pd.Timestamp(reach.date())
        seen = np.where(by_day, facts["known_at"] <= midnight, facts["known_at"] <= reach)
        figures = sec_figures(facts.loc[seen].reset_index(drop=True), table, items)
        wanted, _ = overlay_sec_figures(vendor, figures, with_sources=False)
        wanted = wanted.sort_values(["period_end", "frequency"], kind="stable")

        mask = filed.seen(np.datetime64(reach), np.datetime64(reach.date(), "us"))
        found = filed.merge(
            mask,
            np.array(vendor["period_end"].tolist(), dtype="datetime64[D]"),
            np.array([CADENCES.index(f) for f in vendor["frequency"]], dtype=np.int64),
            np.array(vendor["available_date"].tolist(), dtype="datetime64[D]"),
            {c: vendor[c].to_numpy(dtype=float) for c in [*items, "source"]},
        )
        assert found.period_end.astype(object).tolist() == wanted["period_end"].tolist()
        assert found.frequency.tolist() == wanted["frequency"].tolist()
        for name in [*items, "source"]:
            np.testing.assert_array_equal(
                found.columns[name], pd.to_numeric(wanted[name]).to_numpy(dtype=float), name
            )
        new = wanted["available_date"].isna().to_numpy()
        first = [d + timedelta(days=1) for d in wanted["filing_date"][new]]
        assert found.available[new].astype(object).tolist() == first
        placed, added = placed + len(figures), added + int(new.sum())
    assert placed > 50 and added > 5, "the filings must fill cells and add periods"


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    yield db
    db.close()


def test_only_a_us_listing_with_filings_has_any(lake: Any) -> None:
    assert read_filed(lake, TICKER, STATEMENT_COLUMNS) == {}
    facts = _stored(np.random.default_rng(1))
    lake.upsert_filed_facts(facts)
    assert set(read_filed(lake, TICKER, STATEMENT_COLUMNS)) == set(STATEMENT_COLUMNS)
    assert read_filed(lake, "BBB.US", STATEMENT_COLUMNS) == {}
    lake.upsert_filed_facts(facts.assign(ticker="AAA.LSE", issuer_cik="9"))
    assert read_filed(lake, "AAA.LSE", STATEMENT_COLUMNS) == {}


def test_a_lake_from_before_the_filings_reads_as_none(lake: Any) -> None:
    lake.con.execute("DROP TABLE filed_fact_versions")
    assert read_filed(lake, TICKER, STATEMENT_COLUMNS) == {}
    assert read_filed(object(), TICKER, STATEMENT_COLUMNS) == {}


def test_a_failed_read_is_not_taken_for_a_company_without_filings(
    lake: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The preview would show the vendor's figures as if they were the ones
    a backtest reads."""
    lake.upsert_filed_facts(_stored(np.random.default_rng(1)))

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("disk")

    monkeypatch.setattr(lake, "get_filed_facts", broken)
    with pytest.raises(RuntimeError, match="disk"):
        read_filed(lake, TICKER, STATEMENT_COLUMNS)


def test_the_first_day_of_a_new_period_is_the_day_after_its_filing() -> None:
    row = _facts(np.random.default_rng(1), 1).iloc[[0]]
    facts = row.assign(
        line_item="revenue",
        concept="us-gaap:Revenues",
        unit="USD",
        period_start=date(2022, 1, 1),
        period_end=date(2022, 3, 31),
        form="10-Q",
        filing_date=date(2022, 5, 2),
        known_at=datetime(2022, 5, 2, 16),
        known_at_basis="acceptance",
        value=7.0,
    )
    filed = FiledStatement.of(facts, "income_statement", ["revenue"])
    none = np.array([], dtype="datetime64[D]")
    late = np.datetime64(datetime(2022, 5, 3))
    out = filed.merge(filed.seen(late, late), none, none.astype(np.int64), none, {})
    assert out.available.astype(object).tolist() == [date(2022, 5, 3)]
    assert out.frequency.tolist() == ["Q"]
