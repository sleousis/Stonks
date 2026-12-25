"""Factor tear sheets (roadmap 22.3): IC per horizon, by sector, asset class
and size, returns per quantile, factor alpha and beta, a monthly IC heatmap
and turnover, for any factor."""

from __future__ import annotations

import math
from datetime import date
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.factors.base import ExpressionFactor, Factor
from stonks.factors.engine import PanelRequest, panel_from_lake
from stonks.factors.expression import next_open_label
from stonks.factors.tearsheet import TearSheetOptions, factor_tearsheet
from stonks.reporting.factors import render_factor_page
from stonks.store.lake import DuckDBLake

DATES = pd.bdate_range("2024-01-01", "2024-12-31")
TICKERS = [f"Q{i:02d}.US" for i in range(20)]
START, END = date(2024, 1, 1), date(2024, 12, 31)


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    rng = np.random.default_rng(5)
    frames = []
    for i, ticker in enumerate(TICKERS):
        opens = 50.0 * np.exp(np.cumsum(rng.normal(0.0003, 0.02, len(DATES))))
        closes = opens * np.exp(rng.normal(0, 0.005, len(DATES)))
        frames.append(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": [d.date() for d in DATES],
                    "open": opens,
                    "high": np.maximum(opens, closes) * 1.01,
                    "low": np.minimum(opens, closes) * 0.99,
                    "close": closes,
                    "adj_close": closes,
                    "volume": 1_000_000.0 * (i + 1),
                }
            )
        )
    db = DuckDBLake(tmp_path_factory.mktemp("ts") / "lake.duckdb")
    db.migrate()
    db.upsert_prices(pd.concat(frames, ignore_index=True))
    for i, ticker in enumerate(TICKERS):
        db.con.execute(
            "INSERT INTO instruments (id, asset_class, sector) VALUES (?, ?, ?)",
            [ticker, "equity" if i < 15 else "crypto", "Tech" if i % 2 else "Energy"],
        )
    yield db
    db.close()


class Oracle(Factor):
    """Knows the next ``h``-bar open-to-open return: IC 1 at horizon ``h``.
    A test double only; real factors cannot read the future."""

    kind = "expression"
    family = "test"
    description = "the future"

    def __init__(self, horizon: int, sign: int = 1) -> None:
        self.id = f"oracle{horizon}"
        self.horizon = horizon
        self.sign = sign

    def panel(self, lake: Any, request: PanelRequest, dates=None) -> pd.DataFrame:
        out = self.sign * panel_from_lake(next_open_label(self.horizon), lake, request)
        return out if dates is None else out.reindex(dates)

    def values_at(self, lake, tickers, as_of, interval=None):  # pragma: no cover
        raise NotImplementedError


def _request(tickers=TICKERS) -> PanelRequest:
    return PanelRequest(tuple(tickers), START, END)


def test_an_oracle_has_perfect_ic_and_ordered_quantiles(lake):
    sheet = factor_tearsheet(
        Oracle(5), lake, _request(), TearSheetOptions(horizons=(1, 5), every_bars=5)
    )
    assert sheet.status == "ok"
    by_h = {h.horizon: h for h in sheet.horizons}
    assert by_h[5].mean_ic == pytest.approx(1.0)
    assert by_h[5].hit_rate == pytest.approx(1.0)
    means = by_h[5].quantile_means
    assert len(means) == 5
    assert all(a < b for a, b in zip(means, means[1:], strict=False))
    assert by_h[5].spread_mean > 0
    assert sheet.ic_horizon == 5
    # alpha of the long-short book over the equal-weight universe
    assert sheet.alpha_beta.alpha_annual > 0
    assert sheet.alpha_beta.n_periods > 10
    # cumulative returns per quantile: the top bucket ends highest
    ends = [series[-1] for series in sheet.quantile_curves.series]
    assert ends[-1] == max(ends)
    assert len(sheet.quantile_curves.dates) == len(sheet.quantile_curves.series[0])


def test_ic_by_sector_asset_class_and_size(lake):
    sheet = factor_tearsheet(
        Oracle(5), lake, _request(), TearSheetOptions(horizons=(5,), every_bars=5, min_names=3)
    )
    sectors = {g.group: g for g in sheet.ic_by_group["sector"]}
    assert set(sectors) == {"Tech", "Energy"}
    assert sectors["Tech"].mean_ic == pytest.approx(1.0)
    classes = {g.group for g in sheet.ic_by_group["asset_class"]}
    assert classes == {"equity", "crypto"}
    sizes = [g.group for g in sheet.ic_by_group["size"]]
    assert sizes == ["small", "mid", "large"]
    assert sheet.size_basis == "dollar_volume"


def test_size_uses_market_cap_when_the_lake_has_it(lake, tmp_path):
    rows = [
        {"ticker": t, "date": d.date(), "market_cap": 1e9 * (20 - i)}
        for i, t in enumerate(TICKERS)
        for d in DATES[::5]
    ]
    lake.upsert_market_cap_history(pd.DataFrame(rows))
    try:
        sheet = factor_tearsheet(
            Oracle(5), lake, _request(), TearSheetOptions(horizons=(5,), every_bars=5)
        )
        assert sheet.size_basis == "market_cap"
    finally:
        lake.con.execute("DELETE FROM market_cap_history")


def test_monthly_heatmap_and_turnover(lake):
    sheet = factor_tearsheet(
        Oracle(5), lake, _request(), TearSheetOptions(horizons=(5,), every_bars=5)
    )
    assert [row.year for row in sheet.monthly_ic] == [2024]
    months = sheet.monthly_ic[0].months
    assert len(months) == 12
    assert months[0] == pytest.approx(1.0)
    assert months[11] is None or months[11] == pytest.approx(1.0)
    assert 0 <= sheet.top_quantile_turnover <= 1
    assert len(sheet.ic_series) == sheet.horizons[0].n_dates


def test_labels_never_read_past_the_window_end(lake):
    """The last dates have no forward return inside the window, so they
    carry no IC (P12)."""
    sheet = factor_tearsheet(
        Oracle(21), lake, _request(), TearSheetOptions(horizons=(21,), every_bars=1)
    )
    last = pd.Timestamp(sheet.ic_series[-1][0])
    assert last <= pd.Timestamp(DATES[-23])


def test_a_real_factor_and_its_direction(lake):
    factor = ExpressionFactor("rev5", "Ref($close, 5)/$close-1", family="reversal")
    sheet = factor_tearsheet(factor, lake, _request(), TearSheetOptions(horizons=(1, 5)))
    assert sheet.status == "ok"
    assert all(math.isfinite(h.mean_ic) for h in sheet.horizons)
    assert sheet.factor["id"] == "rev5"
    assert 0 < sheet.coverage <= 1
    flipped = factor_tearsheet(
        Oracle(5, sign=-1), lake, _request(), TearSheetOptions(horizons=(5,), every_bars=5)
    )
    assert flipped.horizons[0].mean_ic == pytest.approx(-1.0)


def test_small_universe_is_not_applicable(lake):
    sheet = factor_tearsheet(Oracle(5), lake, _request(TICKERS[:4]), TearSheetOptions())
    assert sheet.status == "n/a"
    assert "at least" in sheet.note
    assert sheet.horizons == []


def test_options_are_checked():
    with pytest.raises(ValueError, match="horizon"):
        TearSheetOptions(horizons=(0,))
    with pytest.raises(ValueError, match="every_bars"):
        TearSheetOptions(every_bars=0)
    with pytest.raises(ValueError, match="quantiles"):
        TearSheetOptions(n_quantiles=1)


def test_to_dict_is_json_safe_and_renders(lake):
    import json

    sheet = factor_tearsheet(
        Oracle(5), lake, _request(), TearSheetOptions(horizons=(1, 5), every_bars=5)
    )
    payload = sheet.to_dict()
    text = json.dumps(payload, allow_nan=False)
    assert "monthly_ic" in text
    page = render_factor_page(sheet)
    assert page.startswith("<!doctype html>")
    assert "oracle5" in page
    assert "Monthly IC" in page
    small = factor_tearsheet(Oracle(5), lake, _request(TICKERS[:4]), TearSheetOptions())
    assert "n/a" in render_factor_page(small)


# ---- REQ-UNIV-FAC-8, REQ-UNIV-XC-4: the sector known on each date --------------------


def test_ic_by_sector_uses_the_sector_known_on_each_date(lake):
    """The Tech names are relabeled Health on 2024-07-01. Dates before that
    count them as Tech, later dates as Health, and today's label never
    reaches back (P12)."""
    tech = [t for i, t in enumerate(TICKERS) if i % 2]
    rows = [(t, "Tech", "1970-01-01") for t in tech] + [(t, "Health", "2024-07-01") for t in tech]
    lake.con.executemany(
        "INSERT INTO instrument_sector_versions (ticker, sector, known_at) VALUES (?, ?, ?)",
        rows,
    )
    try:
        sheet = factor_tearsheet(
            Oracle(5), lake, _request(), TearSheetOptions(horizons=(5,), every_bars=5, min_names=3)
        )
    finally:
        lake.con.execute("DELETE FROM instrument_sector_versions")
    sectors = {g.group: g for g in sheet.ic_by_group["sector"]}
    assert set(sectors) == {"Tech", "Energy", "Health"}
    energy, tech_ic, health = sectors["Energy"], sectors["Tech"], sectors["Health"]
    assert 0 < tech_ic.n_dates < energy.n_dates
    assert 0 < health.n_dates < energy.n_dates
    assert tech_ic.n_dates + health.n_dates == energy.n_dates
    assert health.mean_ic == pytest.approx(1.0)


def test_an_intraday_sheet_never_takes_a_label_seen_later_that_day(lake):
    """The bar that starts at midnight closes at 01:00: a relabel at 10:00
    is not known on it, only from the 09:00 bar's close on (P12)."""
    from stonks.core.interval import Interval
    from stonks.factors.tearsheet import _sectors_by_date

    lake.con.executemany(
        "INSERT INTO instrument_sector_versions (ticker, sector, known_at) VALUES (?, ?, ?)",
        [("Q01.US", "Tech", "2024-01-01"), ("Q01.US", "Health", "2024-07-01 10:00:00")],
    )
    request = PanelRequest(("Q01.US",), START, END, interval=Interval.HOUR_1)
    stamps = pd.DatetimeIndex(["2024-07-01 00:00", "2024-07-01 08:00", "2024-07-01 09:00"])
    try:
        known = _sectors_by_date(lake, request, stamps)
        assert [known(t) for t in range(3)] == [["Tech"], ["Tech"], ["Health"]]
    finally:
        lake.con.execute("DELETE FROM instrument_sector_versions")


# ---- REQ-UNIV-FAC-9: the spread after the cost model's estimate ------------------------


def _costs(half_spread_bps: float, fee_bps: float = 0.0):
    from stonks.backtest.costs import AssetClassCosts, CostModelSettings

    one = AssetClassCosts(half_spread_bps=half_spread_bps, fee_bps=fee_bps)
    return CostModelSettings(default=one, asset_classes={"equity": one})


def test_the_spread_after_costs_charges_both_legs_turnover(lake):
    opts = TearSheetOptions(horizons=(5,), every_bars=5)
    sheet = factor_tearsheet(Oracle(5), lake, _request(), opts, costs=_costs(8.0, 2.0))
    net = sheet.spread_after_costs
    assert net is not None
    assert net.one_way_bps == pytest.approx(10.0)
    assert net.asset_class == "equity"  # the universe's most common class
    assert net.period_bars == 5
    assert 0 < net.long_turnover <= 1 and 0 < net.short_turnover <= 1
    # each leg sells and buys the share it replaces: two one-way trades
    expected = 2 * (net.long_turnover + net.short_turnover) * 10.0 / 10_000
    assert net.costs_mean == pytest.approx(expected)
    assert net.net_mean == pytest.approx(net.gross_mean - net.costs_mean)
    assert net.gross_mean > net.net_mean > 0
    assert net.net_annual == pytest.approx(net.net_mean * net.periods_per_year)
    assert "Best minus worst bucket after costs" in render_factor_page(sheet)


def test_zero_costs_leave_the_spread_and_no_cost_model_shows_none(lake):
    opts = TearSheetOptions(horizons=(5,), every_bars=5)
    free = factor_tearsheet(Oracle(5), lake, _request(), opts, costs=_costs(0.0))
    assert free.spread_after_costs is not None
    assert free.spread_after_costs.net_mean == pytest.approx(free.spread_after_costs.gross_mean)
    assert factor_tearsheet(Oracle(5), lake, _request(), opts).spread_after_costs is None


def test_a_window_too_short_for_turnover_shows_no_figure_after_costs(lake):
    """One period has no turnover to charge, so its return before costs
    is never shown as the return after them."""
    request = PanelRequest(tuple(TICKERS), date(2024, 3, 1), date(2024, 3, 12))
    opts = TearSheetOptions(horizons=(5,), every_bars=20)
    sheet = factor_tearsheet(Oracle(5), lake, request, opts, costs=_costs(8.0))
    assert sheet.spread_after_costs is None


def test_the_book_after_costs_follows_the_factor_direction(lake):
    """A factor where lower is better buys the bottom bucket: its book earns
    the same gross spread as the oracle, not its negative."""

    class LowIsBest(Oracle):
        direction = -1

    opts = TearSheetOptions(horizons=(5,), every_bars=5)
    up = factor_tearsheet(Oracle(5), lake, _request(), opts, costs=_costs(5.0))
    down = factor_tearsheet(LowIsBest(5, sign=-1), lake, _request(), opts, costs=_costs(5.0))
    assert up.spread_after_costs is not None and down.spread_after_costs is not None
    assert down.spread_after_costs.gross_mean == pytest.approx(up.spread_after_costs.gross_mean)


def test_a_tear_sheet_shows_its_evidence_and_coverage_per_year(lake):
    # REQ-LEAD-HIST-2 and -3: sector labels stored before versions existed
    # count as assumed, and coverage is split by active and delisted names
    sheet = factor_tearsheet(Oracle(5), lake, _request(), TearSheetOptions(horizons=(5,)))
    evidence = sheet.to_dict()["evidence"]
    assert [y["year"] for y in evidence["sectors"]] == [2024]
    assert evidence["sentence"].startswith("Not point in time: sector labels in 2024")
    (year,) = sheet.coverage_by_year
    assert year["year"] == 2024 and year["active"] == len(TICKERS) and year["delisted"] == 0
