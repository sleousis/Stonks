"""No library factor changes a value when the future is corrupted
(REQ-UNIV-FAC-20, P12).

Two lakes share one past. The second also holds wrong rows of every table a
factor reads, all dated or first seen after the decision day: prices that
jump, a split, restated annual reports, insider trades, new analyst
estimates, a new sector. Each factor is asked for its panel up to the end of
the wrong rows and for its values on the decision day. Up to that day the
answers must be the same on both lakes.

The factors come from the registry, so a new one is tested by being in the
library. One that reads a table with no wrong rows here fails until
:data:`PLANTS` can plant some.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.factors.base import Factor
from stonks.factors.engine import PanelRequest
from stonks.factors.registry import factor_catalog
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from tests.unit.test_quant_value import _normal_year, _write_years

CATALOG = factor_catalog()
TICKERS = tuple(f"{c}.US" for c in "ABCDEFGH")
#: What the beta metric measures against.
BENCHMARK = "SPY.US"
#: Enough bars before the decision for the longest warm-up in the library.
N_PAST = max(f.lookback_bars for f in CATALOG.values()) + 60
N_FUTURE = 25
DATES = pd.bdate_range(end="2024-08-02", periods=N_PAST + N_FUTURE)
D = DATES[N_PAST - 1].to_pydatetime()  # the decision day
LATER = DATES[-1].to_pydatetime()
#: When the wrong rows were first seen or published.
SEEN = D + timedelta(days=3)
#: The days a panel is compared on: some before the decision, and the day.
SAMPLE = pd.DatetimeIndex([DATES[N_PAST - 40], DATES[N_PAST - 8], DATES[N_PAST - 1]])
YEARS = [D.year - 4, D.year - 3, D.year - 2, D.year - 1]


# ---- the past -----------------------------------------------------------------------


def _bars(future: bool) -> pd.DataFrame:
    frames = []
    n = len(DATES) if future else N_PAST
    for i, ticker in enumerate((*TICKERS, BENCHMARK)):
        rng = np.random.default_rng(50 + i)
        close = (30.0 + 9 * i) * np.exp(np.cumsum(rng.normal(0.0004, 0.014, len(DATES))))
        gap = rng.normal(0.0, 0.006, len(DATES))
        up, down = rng.uniform(0.0, 0.012, len(DATES)), rng.uniform(0.0, 0.012, len(DATES))
        volume = np.round(1e6 * np.exp(rng.normal(0.0, 0.5, len(DATES))))
        close[N_PAST:] *= 8.0 if i % 2 == 0 else 0.1
        volume[N_PAST:] *= 60.0
        open_ = close * (1 + gap)
        frames.append(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": [d.date() for d in DATES],
                    "open": open_,
                    "high": np.maximum(open_, close) * (1 + up),
                    "low": np.minimum(open_, close) * (1 - down),
                    "close": close,
                    "adj_close": close,
                    "volume": volume,
                }
            ).iloc[:n]
        )
    return pd.concat(frames, ignore_index=True)


def _years(i: int, scale: float = 1.0) -> list[dict[str, float]]:
    rows = [_normal_year(i, y, 0.05 - 0.01 * i, 0.01) for y in range(len(YEARS))]
    for y, row in enumerate(rows):
        row["total_assets"] *= 1 + 0.04 * y * (i + 1)
        row["common_stock_shares_outstanding"] *= 1 + 0.01 * y * (i + 1)
    return [{k: v * scale for k, v in row.items()} for row in rows]


def _trades(day: date, known: datetime, value: float, code: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": t,
            "transaction_date": day,
            "filing_date": known.date(),
            "owner_name": f"Owner {code}",
            "owner_cik": "1",
            "owner_relation": "officer",
            "owner_title": None,
            "transaction_code": code,
            "acquired_disposed": "A" if code == "P" else "D",
            "shares": 1.0,
            "price": value * (i + 1),
            "value": value * (i + 1),
            "post_transaction_amount": None,
            "sec_link": f"{t}{day}{code}",
            "known_at": known,
        }
        for i, t in enumerate(TICKERS)
    )


def _estimates(now: float) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": t,
            "period_end": date(D.year, 12, 31),
            "period_relative": "current_year",
            "eps_trend_current": now + 0.1 * i,
            "eps_trend_30d_ago": 2.0,
        }
        for i, t in enumerate(TICKERS)
    )


def _rates(first: date, last: date, rate: float) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "base_currency": "EUR",
            "quote_currency": "USD",
            "observation_date": day.date(),
            "rate": rate,
            "source": "test",
        }
        for day in pd.bdate_range(first, last)
    )


def _dividends(day: date, amount: float) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": t,
            "ex_date": day,
            "amount": amount * (i + 1),
            "currency": None,
            "pay_date": None,
            "record_date": None,
            "declaration_date": None,
        }
        for i, t in enumerate(TICKERS)
    )


def _caps(day: date, cap: float) -> pd.DataFrame:
    return pd.DataFrame(
        {"ticker": t, "date": day, "market_cap": cap * (i + 1)} for i, t in enumerate(TICKERS)
    )


def _profiles(sectors: Sequence[str]) -> pd.DataFrame:
    return pd.DataFrame(
        {"id": t, "asset_class": "equity", "sector": sectors[i % len(sectors)]}
        for i, t in enumerate(TICKERS)
    )


def _past(lake: DuckDBLake) -> None:
    before = D - timedelta(days=400)
    for i, ticker in enumerate(TICKERS):
        _write_years(lake, ticker, _years(i), fiscal_years=YEARS)
    for table in ("income_statement", "balance_sheet", "cash_flow_statement"):
        # each report was first seen on the day it was filed
        lake.con.execute(f"UPDATE {table}_versions SET known_at = CAST(filing_date AS TIMESTAMP)")
    lake.upsert_shares_outstanding(
        pd.DataFrame({"ticker": TICKERS, "date": before.date(), "shares": 100.0})
    )
    lake.upsert_insider_transactions(
        pd.concat(
            [
                _trades((D - timedelta(days=60)).date(), D - timedelta(days=58), 300.0, "P"),
                _trades((D - timedelta(days=61)).date(), D - timedelta(days=58), 100.0, "S"),
            ],
            ignore_index=True,
        )
    )
    lake.upsert_analyst_forecasts(_estimates(2.2), known_at=D - timedelta(days=90))
    lake.upsert_instrument_profile(_profiles(["Tech", "Energy"]), known_at=before)
    # half the names trade in euros, so money metrics need the rate of the day
    lake.con.execute("UPDATE instruments SET currency = 'USD'")
    lake.con.execute("UPDATE instruments SET currency = 'EUR' WHERE id < 'E'")
    lake.upsert_fx_rates(_rates(SAMPLE[0].date() - timedelta(days=30), D.date(), 1.1))
    lake.upsert_dividends(_dividends((D - timedelta(days=100)).date(), 0.3))
    for day in SAMPLE[:2]:
        lake.upsert_market_cap_history(_caps(day.date(), 5e9))


# ---- the corrupted future -------------------------------------------------------------


def _plant_reports(lake: DuckDBLake) -> None:
    """Every past year restated after the decision, on its old filing dates."""
    for statement, write in (
        ("income_statement", lake.upsert_income_statement),
        ("balance_sheet", lake.upsert_balance_sheet),
        ("cash_flow_statement", lake.upsert_cash_flow_statement),
    ):
        rows = pd.concat(
            [lake.get_statement_history(statement, t) for t in TICKERS], ignore_index=True
        ).drop(columns=["available_date"])
        rng = np.random.default_rng(3)
        for column in rows.columns:
            if column not in {"ticker", "period_end", "frequency", "filing_date", "currency"}:
                rows[column] = pd.to_numeric(rows[column]) * rng.uniform(3.0, 40.0, len(rows))
        write(rows, known_at=SEEN)


def _plant_shares(lake: DuckDBLake) -> None:
    lake.upsert_shares_outstanding(
        pd.DataFrame({"ticker": TICKERS, "date": SEEN.date(), "shares": 1.0})
    )


def _plant_split(lake: DuckDBLake) -> None:
    lake.upsert_stock_splits(
        pd.DataFrame({"ticker": ["A.US", "B.US"], "date": SEEN.date(), "ratio": [4.0, 0.1]})
    )


def _plant_trades(lake: DuckDBLake) -> None:
    # one after the decision, one before it that was reported after it
    for day in (SEEN.date(), (D - timedelta(days=5)).date()):
        lake.upsert_insider_transactions(_trades(day, SEEN + timedelta(days=1), 1e9, "S"))


def _plant_estimates(lake: DuckDBLake) -> None:
    lake.upsert_analyst_forecasts(_estimates(-50.0), known_at=SEEN)


def _plant_sectors(lake: DuckDBLake) -> None:
    lake.upsert_instrument_profile(_profiles(["Banks", "Water", "Retail"]), known_at=SEEN)


def _plant_rates(lake: DuckDBLake) -> None:
    lake.upsert_fx_rates(_rates(SEEN.date(), LATER.date(), 9.0))


def _plant_dividends(lake: DuckDBLake) -> None:
    lake.upsert_dividends(_dividends(SEEN.date(), 50.0))


def _plant_caps(lake: DuckDBLake) -> None:
    lake.upsert_market_cap_history(_caps(LATER.date(), 7e15))


#: Table -> what puts wrong rows of the future in it (bars always have some).
PLANTS: dict[str, Callable[[DuckDBLake], None]] = {
    "income_statement": _plant_reports,
    "balance_sheet": _plant_reports,
    "cash_flow_statement": _plant_reports,
    "shares_outstanding": _plant_shares,
    "stock_splits": _plant_split,
    "insider_transactions": _plant_trades,
    "analyst_forecasts": _plant_estimates,
    "instrument_sector_versions": _plant_sectors,
    "fx_rates": _plant_rates,
    "dividends": _plant_dividends,
    "market_cap_history": _plant_caps,
}


def _lake(future: bool) -> DuckDBLake:
    lake = DuckDBLake(Path(":memory:"))
    lake.migrate()
    lake.upsert_prices(_bars(future))
    _past(lake)
    if future:
        for plant in dict.fromkeys(PLANTS.values()):
            plant(lake)
    return lake


@pytest.fixture(scope="module")
def lakes() -> Iterator[tuple[DuckDBLake, DuckDBLake]]:
    past, planted = _lake(False), _lake(True)
    yield past, planted
    past.close()
    planted.close()


# ---- the checks -----------------------------------------------------------------------


def _panel(factor: Factor, lake: Any, end: datetime) -> pd.DataFrame:
    request = PanelRequest(TICKERS, SAMPLE[0].date(), end.date())
    # a factor scored one day at a time is asked for the sampled days
    dates = None if factor.whole_window else SAMPLE
    return factor.panel(lake, request, dates).reindex(SAMPLE)


def _changes(factor: Factor, past: DuckDBLake, planted: DuckDBLake) -> list[str]:
    """What the wrong rows changed in ``factor``'s answers up to the decision."""
    out: list[str] = []
    honest, corrupted = _panel(factor, past, D), _panel(factor, planted, LATER)
    same = np.isclose(corrupted, honest, rtol=1e-6, atol=1e-9, equal_nan=True)
    out += [f"panel on {SAMPLE[r].date()} for {TICKERS[c]}" for r, c in np.argwhere(~same)]
    expected = factor.values_at(past, TICKERS, D)
    view = PitSession(planted).at(D, decision_interval=Interval.DAY_1)
    for how, lake in (("the lake", planted), ("a point-in-time view", view)):
        got = factor.values_at(lake, TICKERS, D)
        if got != pytest.approx(expected, rel=1e-6, abs=1e-9, nan_ok=True):
            out.append(f"values on the decision day through {how}")
    return out


@pytest.mark.parametrize("factor_id", sorted(CATALOG))
def test_a_corrupted_future_changes_no_factor_value(
    factor_id: str, lakes: tuple[DuckDBLake, DuckDBLake]
) -> None:
    factor = CATALOG[factor_id]
    unplanted = set(factor.tables) - set(PLANTS)
    assert not unplanted, f"{factor_id} reads {unplanted}: plant wrong future rows in PLANTS"
    past, planted = lakes
    # a factor with no answer here would pass without being tested
    assert factor.values_at(past, TICKERS, D), f"{factor_id} has no value: seed what it reads"
    assert _panel(factor, past, D).notna().any(axis=None), f"{factor_id} has an empty panel"
    assert _changes(factor, past, planted) == []


def test_the_wrong_rows_reach_every_table(lakes: tuple[DuckDBLake, DuckDBLake]) -> None:
    """After the wrong rows are known the factors do read them, so the check
    above is not passing on rows nothing would ever see."""
    past, planted = lakes
    blind = [
        f.id
        for f in CATALOG.values()
        if not f.whole_window
        and f.values_at(planted, TICKERS, LATER) == f.values_at(past, TICKERS, LATER)
    ]
    assert not blind


class _Peek(Factor):
    """Tomorrow's close, the way a careless factor would read it."""

    id = "peek"
    description = "reads the last stored close"
    family = "test"
    kind = "ranking"

    def _last(self, lake: Any) -> dict[str, float]:
        rows = lake.sql(
            "SELECT ticker, arg_max(close, timestamp) AS close FROM bars GROUP BY ticker"
        )
        return dict(zip(rows["ticker"], rows["close"], strict=True))

    def panel(
        self, lake: Any, request: PanelRequest, dates: pd.DatetimeIndex | None = None
    ) -> pd.DataFrame:
        return pd.DataFrame(self._last(lake), index=SAMPLE)[list(request.universe)]

    def values_at(
        self, lake: Any, tickers: Sequence[str], as_of: datetime, interval: Any = None
    ) -> dict[str, float]:
        return self._last((getattr(lake, "pit_session", None) and lake.pit_session.lake) or lake)


def test_a_factor_that_peeks_is_caught(lakes: tuple[DuckDBLake, DuckDBLake]) -> None:
    assert _changes(_Peek(), *lakes)
