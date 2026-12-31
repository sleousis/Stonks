"""Forward returns have one rule for tear sheets, the bench, signal checks
and datasets, also when stocks and crypto trade on different days."""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.core.json_safe import json_safe
from stonks.factors.base import ExpressionFactor
from stonks.factors.bench import factor_bench
from stonks.factors.dataset import LABEL, factor_dataset
from stonks.factors.engine import PanelRequest
from stonks.factors.tearsheet import TearSheetOptions, factor_tearsheet
from stonks.features.forward_returns import TickerBars, forward_returns_on, shared_clock
from stonks.lab.dataset import LabDataset
from stonks.lab.signal_eval import score_panel, signal_ic
from stonks.store.lake import DuckDBLake

START, END = date(2024, 1, 1), date(2024, 12, 31)
STOCKS = tuple(f"S{i:02d}.US" for i in range(20))
COINS = tuple(f"C{i:02d}-USD.CC" for i in range(20))
#: What every name earns from one of its bars to the next.
DRIFT = 0.001
FACTOR = ExpressionFactor("noise", "$volume / Ref($volume, 3)")


def _bars(ticker: str, days: pd.DatetimeIndex, rng: np.random.Generator) -> pd.DataFrame:
    price = 50.0 * (1 + DRIFT) ** np.arange(len(days))
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": days.date,
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "adj_close": price,
            "volume": rng.uniform(1e5, 1e6, len(days)),
        }
    )


def _lake(names: dict[str, pd.DatetimeIndex]) -> DuckDBLake:
    rng = np.random.default_rng(1)
    lake = DuckDBLake(":memory:")
    lake.migrate()
    lake.upsert_prices(pd.concat([_bars(t, d, rng) for t, d in names.items()], ignore_index=True))
    lake.con.executemany(
        "INSERT INTO instruments (id, asset_class) VALUES (?, ?)",
        [(t, "crypto" if t.endswith(".CC") else "equity") for t in names],
    )
    return lake


@pytest.fixture(scope="module")
def mixed():
    week, every = pd.bdate_range(START, END), pd.date_range(START, END)
    # New York rests on these days
    week = week.drop(["2024-01-01", "2024-07-04", "2024-11-28", "2024-12-25"])
    lake = _lake(dict.fromkeys(STOCKS, week) | dict.fromkeys(COINS, every))
    yield lake
    lake.close()


class _Volume:
    """The factor as a strategy's score."""

    id = "volume_signal"
    applicable_asset_classes = ("equity", "crypto")
    label_horizon_bars = 0
    required_history_bars = 0
    params: dict = {}

    def __init__(self, params=None) -> None:
        self.values: pd.DataFrame | None = None

    def estimate_return(self, ticker, as_of, lake):
        if self.values is None:
            panel = FACTOR.panel(lake, PanelRequest((*STOCKS, *COINS), START, END))
            self.values = panel
        value = self.values[ticker].get(pd.Timestamp(as_of), math.nan)
        return None if math.isnan(value) else float(value)

    def decide(self, my_picks, portfolio, prices, as_of):
        return []


def _dataset(lake, universe) -> LabDataset:
    return LabDataset(lake=lake, universe=list(universe), start=START, end=END, benchmark="none")


def _ends(lake, universe) -> list[float]:
    sheet = factor_tearsheet(
        FACTOR, lake, PanelRequest(universe, START, END), TearSheetOptions(horizons=(5,))
    )
    assert sheet.status == "ok"
    return [curve[-1] for curve in sheet.quantile_curves.series]


def test_curves_of_stocks_and_crypto_never_count_a_day_twice(mixed):
    stocks, coins = _ends(mixed, STOCKS), _ends(mixed, COINS)
    both = _ends(mixed, (*STOCKS, *COINS))
    for low, high, end in zip(stocks, coins, both, strict=True):
        middle = math.sqrt((1 + low) * (1 + high)) - 1
        assert low < end < high
        assert end == pytest.approx(middle, abs=0.03)


def test_every_name_is_scored_on_every_shared_date(mixed):
    universe = (*STOCKS, *COINS)
    sheet = factor_tearsheet(
        FACTOR, mixed, PanelRequest(universe, START, END), TearSheetOptions(horizons=(5,))
    )
    days = pd.DatetimeIndex([d for d, _ in sheet.ic_series])
    assert (days.day_of_week < 5).all()
    # all but the first date, which has no bar three bars before it
    assert sheet.coverage > 0.97
    # a year of the shared clock is a year of the stocks' sessions
    assert sheet.quantile_curves.dates[-1] > "2024-12-15"


def test_a_signal_check_and_the_bench_agree_with_the_tear_sheet(mixed):
    universe = (*STOCKS, *COINS)
    request = PanelRequest(universe, START, END)
    sheet = factor_tearsheet(FACTOR, mixed, request, TearSheetOptions(horizons=(5,)))
    want = sheet.horizons[0]
    row = factor_bench([FACTOR], mixed, request, horizon=5).rows[0]
    assert (row.n_dates, row.mean_ic) == (want.n_dates, pytest.approx(want.mean_ic))
    signal = signal_ic(_Volume(), _dataset(mixed, universe), horizons=(5,), max_workers=1)
    got = signal.horizons[0]
    assert (got.n_dates, got.mean_ic) == (want.n_dates, pytest.approx(want.mean_ic))
    assert got.quantile_means == pytest.approx(want.quantile_means)
    # five sessions are seven days, so a coin earns more than a stock in them
    assert (1 + DRIFT) ** 5 - 1 < np.mean(got.quantile_means) < (1 + DRIFT) ** 7 - 1


def test_one_calendar_keeps_every_bar(mixed):
    panel = score_panel(_Volume(), _dataset(mixed, COINS), (START, END), max_workers=1)
    assert len(panel) == 366
    panel = score_panel(_Volume(), _dataset(mixed, STOCKS), (START, END), max_workers=1)
    assert len(panel) == 258


def test_names_that_never_trade_at_the_same_time_are_refused():
    """Hourly stock bars start at half past, crypto bars at the hour: there
    is no moment to rank them at, and the result says so."""
    from stonks.core.interval import Interval

    days = pd.bdate_range("2024-03-04", "2024-03-29")
    half_past = pd.DatetimeIndex([d + pd.Timedelta(hours=14.5 + h) for d in days for h in range(6)])
    on_the_hour = pd.date_range("2024-03-04", "2024-03-29 23:00", freq="h")
    rng = np.random.default_rng(2)
    with DuckDBLake(":memory:") as lake:
        lake.migrate()
        for ticker, stamps in [(t, half_past) for t in STOCKS] + [(t, on_the_hour) for t in COINS]:
            frame = _bars(ticker, stamps, rng).drop(columns="date").assign(timestamp=stamps)
            lake.upsert_bars(frame, Interval.HOUR_1)
        universe = (*STOCKS, *COINS)
        request = PanelRequest(universe, date(2024, 3, 4), date(2024, 3, 29), Interval.HOUR_1)
        sheet = factor_tearsheet(FACTOR, lake, request)
        bench = factor_bench([FACTOR], lake, request)
        dataset = LabDataset(
            lake=lake,
            universe=list(universe),
            start=request.start,
            end=request.end,
            interval=Interval.HOUR_1,
            benchmark="none",
        )
        signal = signal_ic(_Volume(), dataset, max_workers=1)
    for result in (sheet, bench, signal):
        assert result.status == "n/a"
        assert "same time" in result.note


# ---- an open of zero is no price --------------------------------------------------------


def test_an_open_of_zero_gives_no_return_anywhere():
    days = pd.bdate_range("2024-01-01", periods=80)
    with _lake(dict.fromkeys(STOCKS, days)) as lake:
        lake.con.execute(
            "UPDATE bars SET open = 0 WHERE ticker = ? AND timestamp = ?", [STOCKS[0], days[41]]
        )
        request = PanelRequest(STOCKS, days[0].date(), days[-1].date())
        opts = TearSheetOptions(horizons=(5,), every_bars=5)
        sheet = factor_tearsheet(FACTOR, lake, request, opts)
        data = factor_dataset([FACTOR], lake, request, label_horizon=5)
        ds = LabDataset(
            lake=lake,
            universe=list(STOCKS),
            start=request.start,
            end=request.end,
            benchmark="none",
        )
        signal = signal_ic(_Volume(), ds, horizons=(5,), every_bars=5, max_workers=1)
    flat = (1 + DRIFT) ** 5 - 1
    assert sheet.horizons[0].quantile_means == pytest.approx([flat] * 5)
    assert signal.horizons[0].quantile_means == pytest.approx([flat] * 5)
    label = data[LABEL].xs(STOCKS[0], level="ticker")
    assert np.isnan(label[days[35]]) and np.isnan(label[days[40]])
    assert label.dropna().to_numpy() == pytest.approx(flat)


# ---- the clock itself --------------------------------------------------------------------


def _ticker_bars(days: pd.DatetimeIndex) -> TickerBars:
    return TickerBars(days, np.linspace(10.0, 20.0, len(days)))


def test_a_stray_weekend_bar_does_not_make_a_mixed_universe():
    week = pd.bdate_range("2024-01-01", "2024-06-28")
    stray = week.append(pd.DatetimeIndex(["2024-03-09"])).sort_values()
    clock = shared_clock({"A": _ticker_bars(week), "B": _ticker_bars(stray)})
    assert not clock.mixed and len(clock.stamps) == len(week) + 1


def test_the_years_before_the_first_stock_are_kept():
    coin = _ticker_bars(pd.date_range("2024-01-01", "2024-06-30"))
    stock = _ticker_bars(pd.bdate_range("2024-04-01", "2024-06-28"))
    clock = shared_clock({"C": coin, "S": stock})
    assert clock.mixed
    assert clock.stamps[0] == pd.Timestamp("2024-01-01")
    later = clock.stamps[clock.stamps >= "2024-04-01"]
    assert (later[later <= "2024-06-28"].day_of_week < 5).all()


def test_a_name_that_did_not_open_in_between_has_no_return():
    days = pd.bdate_range("2024-01-01", periods=10)
    bars = {"A": _ticker_bars(days), "H": _ticker_bars(days.delete([3, 4, 5]))}
    clock = shared_clock(bars)
    got = forward_returns_on(bars, (1, 5), days, ["A", "H"], clock)
    assert np.isnan(got[1].loc[days[2], "H"])  # halted until after the step
    opens = bars["H"].opens
    assert got[5].loc[days[2], "H"] == pytest.approx(opens[5] / opens[3] - 1)
    # nothing after the last bar is read (P12)
    assert got[5]["A"].notna().sum() == 4


def test_plain_json_types():
    raw = {"a": [np.float64("nan"), np.int64(3), True, "x"], "b": (math.inf, 1.5, None)}
    assert json_safe(raw) == {"a": [None, 3, True, "x"], "b": [None, 1.5, None]}
