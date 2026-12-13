"""Two lakes with one past, one of them with a planted future (BL-49, P12).

``build_lake(False)`` holds rows up to the decision day :data:`D`.
``build_lake(True)`` holds the same rows and, after :data:`D`, future rows of
every kind a strategy may read: bars whose prices would flip any signal, a
statement filed later, later macro prints, a later share count, split,
dividend, bond yield, TVL print, earnings report, insider trade, filing and
a new ticker. A decision at or before :data:`D` that
differs between the two has read the future.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from stonks.calendars.store import CalendarStore
from stonks.ingest.calendar_schemas import EarningsEventRow
from stonks.store.lake import DuckDBLake

TICKERS = ["A.US", "B.US", "C.US", "SPY.US"]
N_PAST = 420
DATES = pd.bdate_range("2023-01-02", periods=N_PAST + 30)
D = DATES[N_PAST - 1].to_pydatetime()  # the decision day
LATER = DATES[-1].to_pydatetime()


def _bars(future: bool) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    noise = np.random.default_rng(8)  # apart, so the bar ranges leave the closes alone
    frames = []
    n = len(DATES) if future else N_PAST
    for i, ticker in enumerate(TICKERS):
        close = (40.0 + 15 * i) * np.exp(np.cumsum(rng.normal(0.0006, 0.013, len(DATES))))
        close = close.copy()
        close[N_PAST:] *= 3.0 if i % 2 == 0 else 0.2  # a future that would flip signals
        volume = np.round(1e6 * np.exp(rng.normal(0.0, 0.6, len(DATES))))
        spread = 0.004 + 0.006 * volume / 1e6 * noise.uniform(0.5, 1.5, len(DATES))
        frames.append(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": [d.date() for d in DATES[:n]],
                    "open": close[:n],
                    "high": close[:n] * (1 + spread[:n]),
                    "low": close[:n] * (1 - spread[:n]),
                    "close": close[:n],
                    "adj_close": close[:n],
                    "volume": volume[:n],
                }
            )
        )
    if future:
        frames.append(
            pd.DataFrame(
                {
                    "ticker": "NEW.US",
                    "date": [d.date() for d in DATES[N_PAST:]],
                    "open": 10.0,
                    "high": 10.0,
                    "low": 10.0,
                    "close": 10.0,
                    "adj_close": 10.0,
                    "volume": 1e6,
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def _statements(lake: DuckDBLake, future: bool) -> None:
    ends = [date(2022, 3, 31) + pd.DateOffset(months=3 * k) for k in range(8)]
    rows = []
    for ticker in TICKERS[:3]:
        for k, end in enumerate(ends):
            rows.append(
                {
                    "ticker": ticker,
                    "period_end": end.date(),
                    "frequency": "Q",
                    "filing_date": (end + pd.DateOffset(days=40)).date(),
                    "revenue": 100.0 + k,
                    "net_income": 10.0 + k,
                    "ebit": 12.0 + k,
                    "operating_income": 12.0 + k,
                    "gross_profit": 50.0 + k,
                    "total_assets": 500.0,
                    "total_stockholder_equity": 200.0,
                    "common_stock_shares_outstanding": 1e6,
                }
            )
        if future:
            rows.append(
                {
                    "ticker": ticker,
                    "period_end": D.date() - timedelta(days=5),
                    "frequency": "Q",
                    "filing_date": D.date() + timedelta(days=3),
                    "revenue": 1e6,
                    "net_income": -1e6,
                    "ebit": -1e6,
                    "operating_income": -1e6,
                    "gross_profit": -1e6,
                    "total_assets": 1.0,
                    "total_stockholder_equity": -1.0,
                    "common_stock_shares_outstanding": 1.0,
                }
            )
    frame = pd.DataFrame(rows)
    inc = ["ticker", "period_end", "frequency", "filing_date", "revenue", "net_income"]
    lake.upsert_income_statement(frame[[*inc, "ebit", "operating_income", "gross_profit"]])
    lake.upsert_balance_sheet(
        frame[
            [
                "ticker",
                "period_end",
                "frequency",
                "filing_date",
                "total_assets",
                "total_stockholder_equity",
                "common_stock_shares_outstanding",
            ]
        ]
    )


def _metadata(lake: DuckDBLake, future: bool) -> None:
    past = D.date() - timedelta(days=60)
    later = D.date() + timedelta(days=2)
    days = [past, later] if future else [past]
    lake.upsert_shares_outstanding(
        pd.DataFrame({"ticker": "A.US", "date": days, "shares": [1e6, 1.0][: len(days)]})
    )
    lake.upsert_macro_indicators(
        pd.DataFrame(
            {
                "country_iso": "USA",
                "indicator": ["unemployment_rate", "vix", "vix_3m"] * len(days),
                "observation_date": [d for d in days for _ in range(3)],
                "period": "monthly",
                "country_name": "United States",
                "value": [
                    v for v in ([4.0, 15.0, 17.0], [99.0, 90.0, 10.0])[: len(days)] for v in v
                ],
            }
        )
    )
    lake.upsert_bond_yields(
        pd.DataFrame(
            {
                "ticker": ["US10Y.GBOND", "US3M.GBOND"] * len(days),
                "date": [d for d in days for _ in range(2)],
                "yield_to_maturity": [v for v in ([4.0, 3.0], [1.0, 9.0])[: len(days)] for v in v],
                "clean_price": None,
            }
        )
    )
    n = len(DATES) if future else N_PAST
    tvl = 1e9 * np.exp(np.cumsum(np.random.default_rng(11).normal(0.0, 0.03, len(DATES))))
    tvl[N_PAST:] = 1.0  # a collapse that would flip any TVL signal
    lake.upsert_defi_tvl(
        pd.DataFrame(
            {
                "chain": "ethereum",
                "observation_date": [d.date() for d in DATES[:n]],
                "tvl_usd": tvl[:n],
                "source": "t",
            }
        )
    )
    if future:
        lake.upsert_stock_splits(
            pd.DataFrame({"ticker": ["B.US"], "date": [later], "ratio": [4.0]})
        )
        lake.upsert_dividends(
            pd.DataFrame(
                {
                    "ticker": ["C.US"],
                    "ex_date": [later],
                    "amount": [5.0],
                    "currency": "USD",
                    "pay_date": None,
                    "record_date": None,
                    "declaration_date": None,
                }
            )
        )


def _events(lake: DuckDBLake, future: bool) -> None:
    """Earnings reports, current reports and insider trades."""
    today = D.date()
    ends = [pd.Timestamp(2021, 9, 30) + pd.DateOffset(months=3 * k) for k in range(12)]
    surprises = (0.01, -0.02, 0.03, -0.01, 0.02, -0.03, 0.01, 0.02, -0.01, 0.03, -0.02, 0.40)
    rows = []
    for ticker in TICKERS[:3]:
        for k, (end, surprise) in enumerate(zip(ends, surprises, strict=True)):
            gone = 0.5 if ticker == "A.US" else -0.1  # only A beats in the last quarter
            actual = 1.0 + (surprise * gone if k == 11 else surprise)
            last = today - timedelta(days=4)
            report = last if k == 11 else (end + pd.DateOffset(days=30)).date()
            rows.append((ticker, end.date(), report, actual))
        if future:
            rows.append((ticker, today - timedelta(days=9), today + timedelta(days=3), 99.0))
    CalendarStore(lake).upsert_earnings(
        [
            EarningsEventRow(
                ticker=ticker,
                period_end=end,
                report_date=report,
                before_after_market="before",
                eps_estimate=1.0,
                eps_actual=actual,
                eps_difference=actual - 1.0,
            )
            for ticker, end, report, actual in rows
        ],
        source="t",
    )
    filed = [("A.US", -3)] + ([("B.US", 1), ("C.US", 2)] if future else [])
    lake.upsert_corporate_filings(
        pd.DataFrame(
            [
                {
                    "accession_number": f"0000000001-24-{i:06d}",
                    "ticker": ticker,
                    "issuer_cik": "0000000001",
                    "form": "8-K",
                    "filing_date": today + timedelta(days=days),
                    "known_at": D + timedelta(days=days, hours=15),
                    "items": ["2.02"],
                    "source": "t",
                }
                for i, (ticker, days) in enumerate(filed)
            ]
        )
    )
    lake.upsert_insider_transactions(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "transaction_date": today + timedelta(days=days - 1),
                    "filing_date": today + timedelta(days=days),
                    "owner_name": "Owner",
                    "owner_cik": "1",
                    "owner_relation": "officer",
                    "owner_title": "CEO",
                    "transaction_code": "P",
                    "acquired_disposed": "A",
                    "shares": 1e5,
                    "price": 40.0,
                    "value": 4e6,
                    "post_transaction_amount": 1e6,
                    "sec_link": f"t{days}",
                    "known_at": D + timedelta(days=days, hours=15),
                }
                for ticker, days in filed
            ]
        )
    )


def build_lake(future: bool) -> DuckDBLake:
    lake = DuckDBLake(Path(":memory:"))
    lake.migrate()
    lake.upsert_prices(_bars(future))
    _statements(lake, future)
    _metadata(lake, future)
    _events(lake, future)
    for ticker in [*TICKERS, "NEW.US"]:
        lake.con.execute(
            "INSERT INTO instruments (id, asset_class, sector) VALUES (?, 'equity', 'Tech')",
            [ticker],
        )
    return lake


def default_factory(cls: Any) -> Callable[[], Any]:
    """A maker of ``cls`` on its default parameters, pointed at the lakes' names."""
    names = {s.name for s in cls.parameter_spec()}
    params = {}
    if "ticker" in names:
        params["ticker"] = "A.US"
    if "interval" in names:
        # an intraday-only strategy keeps its own minute interval
        spec = next(s for s in cls.parameter_spec() if s.name == "interval")
        daily = spec.bounds is None or "1d" in spec.bounds
        params["interval"] = "1d" if daily else spec.default
    if "universe" in names:
        params["universe"] = "A.US,B.US,C.US"
    return lambda: cls(params)
