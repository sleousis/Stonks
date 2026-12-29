"""A small lake of option chains for tests of the daily options strategies.

The chains are generated but stored under a source of their own
(``test_vendor``), so the code under test takes them for real quotes.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta

import pandas as pd

from stonks.options.store import OptionStore
from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource
from stonks.store.lake import DuckDBLake

STRIKES = [float(k) for k in range(60, 165, 5)]


def sessions(start: date, end: date) -> list[date]:
    """New York trading days."""
    from stonks.scheduling.calendar import get_calendar

    return [s.date for s in get_calendar("XNYS").sessions(start, end)]


def fill_lake(
    lake: DuckDBLake,
    closes: Mapping[date, float],
    *,
    ticker: str = "XYZ.US",
    chains_from: date | None = None,
    source: str = "test_vendor",
    fx: float | None = 1.10,
    **spec: object,
) -> None:
    """Daily bars, chains and a euro rate for ``closes``."""
    first = min(closes)
    # a flat run-up, so strategies with a lookback have their history
    warm = [first - timedelta(days=n) for n in range(120, 0, -1)]
    series = {d: closes[first] for d in warm if d.weekday() < 5} | dict(closes)
    lake.upsert_prices(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "date": d,
                    "open": c,
                    "high": c,
                    "low": c,
                    "close": c,
                    "adj_close": c,
                    "volume": 1_000_000,
                }
                for d, c in sorted(series.items())
            ]
        )
    )
    made = SyntheticOptionSource(
        {ticker: dict(closes)},
        SyntheticChainSpec(**{"vol": 0.25, "horizon_days": 70, **spec}),  # type: ignore[arg-type]
        fixed_strikes={ticker: STRIKES},
    )
    rows = [r for r in made.fetch_option_quotes(ticker) if r.as_of >= (chains_from or first)]
    OptionStore(lake).upsert_quotes(rows, source)
    if fx is not None:
        lake.upsert_fx_rates(
            pd.DataFrame(
                [
                    {
                        "base_currency": "EUR",
                        "quote_currency": "USD",
                        "observation_date": d,
                        "rate": fx,
                        "source": "test",
                    }
                    for d in sorted(series)
                ]
            )
        )
