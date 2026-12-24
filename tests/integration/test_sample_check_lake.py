"""The sampled second-source check over a real lake (REQ-LEAD-HIST-13).
Hermetic: the SEC fixtures of tests/unit/test_sec_company_facts.py and a
second price source built from canned bars."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.sources.edgar import EdgarDataSource
from stonks.production.price_check import SecondBar, SecondSource
from stonks.production.sample_check import run_sample_check
from stonks.store.lake import DuckDBLake
from tests.unit.test_sec_company_facts import AGENT, _Session

DAYS = pd.bdate_range("2026-01-05", "2026-03-31")


def _bars(ticker: str, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    adj = 100.0 * np.exp(np.cumsum(rng.normal(0, 0.01, len(DAYS))))
    return pd.DataFrame(
        {"ticker": ticker, "date": [d.date() for d in DAYS], "open": adj, "high": adj * 1.01,
         "low": adj * 0.99, "close": adj, "adj_close": adj, "volume": 1000}
    )  # fmt: skip


class _Second(SecondSource):
    """The lake's own adjusted closes, rescaled (another adjustment base),
    with one day of one ticker made wrong."""

    name = "canned"

    def __init__(self, frames: dict[str, pd.DataFrame], wrong: tuple[str, date] | None) -> None:
        self._frames = frames
        self._wrong = wrong

    def series(
        self, tickers: Sequence[str], since: date, until: date
    ) -> dict[str, list[SecondBar] | Exception]:
        out: dict[str, list[SecondBar] | Exception] = {}
        for t in tickers:
            f = self._frames[t]
            f = f[(f["date"] >= since) & (f["date"] <= until)]
            bars = []
            for d, adj in zip(f["date"], f["adj_close"], strict=True):
                bump = 1.2 if self._wrong == (t, d) else 1.0
                bars.append(SecondBar(d, adj * 2.0, adj * 0.5 * bump))
            out[t] = bars
        return out


def fill_lake(db: DuckDBLake) -> dict[str, pd.DataFrame]:
    """Two tickers of bars, a split, a dividend, SEC facts and three stored
    statement values, one of them 3% off the SEC's figure."""
    db.migrate()
    frames = {t: _bars(t, i) for i, t in enumerate(("AAPL.US", "MSFT.US"))}
    for f in frames.values():
        db.upsert_prices(f)
    for ticker in frames:
        db.con.execute("INSERT INTO instruments (id, asset_class) VALUES (?, 'equity')", [ticker])
    db.upsert_stock_splits(
        pd.DataFrame([{"ticker": "MSFT.US", "date": date(2026, 2, 2), "ratio": 2.0}])
    )
    db.upsert_dividends(
        pd.DataFrame(
            [
                {
                    "ticker": "AAPL.US",
                    "ex_date": date(2026, 2, 9),
                    "amount": 0.26,
                    "currency": "USD",
                    "pay_date": None,
                    "record_date": None,
                    "declaration_date": None,
                }
            ]
        )
    )
    IngestPipeline(
        EdgarDataSource(user_agent=AGENT, session=_Session(), sleep=lambda s: None), db
    ).run_filed_facts(["AAPL.US"])
    db.upsert_income_statement(
        pd.DataFrame(
            [
                # the corrected figure: matches the SEC's latest version
                {"ticker": "AAPL.US", "period_end": date(2026, 3, 28), "frequency": "Q",
                 "net_income": 24680000000.0, "revenue": None},
                # the yearly revenue, 3% off
                {"ticker": "AAPL.US", "period_end": date(2025, 9, 27), "frequency": "A",
                 "net_income": None, "revenue": 416161000000.0 * 1.03},
            ]
        )
    )  # fmt: skip
    db.upsert_balance_sheet(
        pd.DataFrame(
            [{"ticker": "AAPL.US", "period_end": date(2025, 9, 27), "frequency": "A",
              "total_assets": 359241000000.0}]
        )
    )  # fmt: skip
    return frames


@pytest.fixture
def lake(tmp_path):
    db = DuckDBLake(tmp_path / "lake.duckdb")
    frames = fill_lake(db)
    yield db, frames
    db.close()


def test_matching_sources_pass_and_a_wrong_statement_value_is_listed(lake):
    db, frames = lake
    check = run_sample_check(db, _Second(frames, None), n_prices=30, n_statements=30, seed=1)
    prices = check.prices
    assert prices.sampled == 30 and prices.compared == 30
    assert prices.matched == 30 and prices.passed and not prices.alert
    statements = check.statements
    assert (statements.sampled, statements.compared, statements.matched) == (3, 3, 2)
    assert statements.alert is True
    [miss] = statements.misses
    assert miss["line_item"] == "revenue" and miss["reference"] == 416161000000.0
    assert check.alert is True
    assert check.to_dict()["statements"]["match_rate"] == pytest.approx(2 / 3)


def test_a_wrong_second_source_day_is_a_price_miss(lake):
    db, frames = lake
    wrong = ("MSFT.US", date(2026, 2, 2))
    check = run_sample_check(db, _Second(frames, wrong), n_prices=30, n_statements=0, seed=1)
    misses = {(m["ticker"], m["day"], m["kind"]) for m in check.prices.misses}
    assert ("MSFT.US", date(2026, 2, 2), "split") in misses
    # the wrong day also bends the return into the next day, and nothing else
    assert {(t, d) for t, d, _ in misses} <= {wrong, ("MSFT.US", date(2026, 2, 3))}
    assert check.prices.alert is True
