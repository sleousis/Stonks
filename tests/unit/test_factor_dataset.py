"""Factor sets and the feature dataset (roadmap 22.8): the Alpha158 set with
a next-open label, as a date-by-ticker table ready for a model."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.factors.dataset import factor_dataset
from stonks.factors.engine import PanelRequest
from stonks.factors.registry import factor_sets, resolve_factors, split_top_level
from stonks.store.lake import DuckDBLake

DATES = pd.bdate_range("2024-01-01", periods=160)
TICKERS = ["A.US", "B.US", "C.US"]


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    rng = np.random.default_rng(3)
    frames = []
    for ticker in TICKERS:
        c = 20.0 * np.exp(np.cumsum(rng.normal(0, 0.01, len(DATES))))
        frames.append(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": [d.date() for d in DATES],
                    "open": c * 0.995,
                    "high": c * 1.01,
                    "low": c * 0.99,
                    "close": c,
                    "adj_close": c,
                    "volume": 1e6,
                }
            )
        )
    db = DuckDBLake(tmp_path_factory.mktemp("ds") / "lake.duckdb")
    db.migrate()
    db.upsert_prices(pd.concat(frames, ignore_index=True))
    yield db
    db.close()


def test_sets_are_the_library_modules():
    sets = factor_sets()
    assert {"alpha158", "classic", "fundamentals"} <= set(sets)
    assert len(sets["alpha158"]) == 157
    assert sets["alpha158"][0] == "KMID"


def test_resolve_factors_mixes_sets_ids_and_formulas():
    got = resolve_factors("classic, KMID, Mean($close, 5)/$close, KMID")
    ids = [f.id for f in got]
    assert ids[: len(factor_sets()["classic"])] == factor_sets()["classic"]
    assert ids.count("KMID") == 1
    assert ids[-1] == "Div(Mean($close,5),$close)"
    assert split_top_level("Ref($close, 5), KMID") == ["Ref($close, 5)", "KMID"]
    with pytest.raises(ValueError, match="at least one"):
        resolve_factors(" , ")


def test_dataset_has_features_and_a_next_open_label(lake):
    request = PanelRequest(tuple(TICKERS), date(2024, 4, 1), date(2024, 8, 1))
    factors = resolve_factors("KMID,ROC5,MA20")
    data = factor_dataset(factors, lake, request, label_horizon=1)
    assert list(data.columns) == ["KMID", "ROC5", "MA20", "label"]
    assert data.index.names == ["timestamp", "ticker"]
    first = data.index.get_level_values("timestamp").min()
    assert first >= pd.Timestamp("2024-04-01")
    # MA20 is warm on the first date: the warm-up was read before the window
    assert data["MA20"].notna().all()
    # the label is O[t+2]/O[t+1]-1 and is empty on the last date of the window
    one = data.xs("A.US", level="ticker")
    raw = lake.sql("SELECT timestamp, open FROM bars WHERE ticker = 'A.US' ORDER BY timestamp")
    opens = raw.set_index(pd.to_datetime(raw["timestamp"]))["open"]
    t = one.index[10]
    pos = opens.index.get_loc(t)
    assert one.loc[t, "label"] == pytest.approx(opens.iloc[pos + 2] / opens.iloc[pos + 1] - 1)
    assert np.isnan(one["label"].iloc[-1])


def test_dataset_without_label_and_on_sampled_dates(lake):
    request = PanelRequest(tuple(TICKERS), date(2024, 4, 1), date(2024, 8, 1))
    dates = pd.DatetimeIndex(DATES[70:100:5])
    data = factor_dataset(resolve_factors("KMID"), lake, request, label_horizon=None, dates=dates)
    assert list(data.columns) == ["KMID"]
    assert set(data.index.get_level_values("timestamp")) == set(dates)


def test_write_dataset_to_csv_and_parquet(lake, tmp_path):
    import duckdb

    from stonks.factors.dataset import write_dataset

    request = PanelRequest(tuple(TICKERS), date(2024, 4, 1), date(2024, 5, 1))
    data = factor_dataset(resolve_factors("KMID"), lake, request)
    write_dataset(data, tmp_path / "d.csv")
    assert pd.read_csv(tmp_path / "d.csv").columns.tolist() == [
        "timestamp",
        "ticker",
        "KMID",
        "label",
    ]
    write_dataset(data, tmp_path / "d.parquet")
    back = duckdb.sql(f"SELECT * FROM read_parquet('{tmp_path / 'd.parquet'}')").df()
    assert len(back) == len(data)
    with pytest.raises(ValueError, match="parquet"):
        write_dataset(data, tmp_path / "d.xlsx")


# ---- REQ-UNIV-FAC-13: cross-sectional normalization fitted on the date alone ---------


def _window():
    return PanelRequest(tuple(TICKERS), date(2024, 4, 1), date(2024, 8, 1))


def test_rank_normalization_ranks_each_date_and_leaves_the_label(lake):
    factors = resolve_factors("ROC5,MA20")
    raw = factor_dataset(factors, lake, _window(), label_horizon=1)
    ranked = factor_dataset(factors, lake, _window(), label_horizon=1, normalize="rank")
    assert list(ranked.columns) == ["ROC5", "MA20", "label"]
    pd.testing.assert_series_equal(ranked["label"], raw["label"])
    for _, day in ranked.groupby(level="timestamp"):
        assert sorted(day["ROC5"].dropna()) == pytest.approx([1 / 3, 2 / 3, 1.0])
    expected = raw["MA20"].groupby(level="timestamp").rank(pct=True)
    pd.testing.assert_series_equal(ranked["MA20"], expected, check_names=False)


def test_zscore_normalization_has_mean_zero_and_unit_spread_each_date(lake):
    factors = resolve_factors("ROC5")
    z = factor_dataset(factors, lake, _window(), label_horizon=None, normalize="zscore")
    by_day = z["ROC5"].groupby(level="timestamp")
    assert np.allclose(by_day.mean(), 0.0, atol=1e-12)
    assert np.allclose(by_day.std(ddof=0), 1.0)


def test_normalization_never_reads_a_later_date(lake):
    """Each date is fitted on its own names only: the rows up to a date are
    the same whether the window ends there or months later (P12)."""
    factors = resolve_factors("ROC5,MA20")
    short = PanelRequest(tuple(TICKERS), date(2024, 4, 1), date(2024, 5, 31))
    for how in ("rank", "zscore"):
        a = factor_dataset(factors, lake, short, label_horizon=None, normalize=how)
        b = factor_dataset(factors, lake, _window(), label_horizon=None, normalize=how)
        pd.testing.assert_frame_equal(a, b.loc[a.index])


def test_a_date_where_every_name_ties_scores_zero(lake):
    """KMID is the same for every name here (open is 0.995 of close): a
    z-score of a flat cross-section is 0, never a division by zero."""
    z = factor_dataset(resolve_factors("KMID"), lake, _window(), normalize="zscore")
    assert np.allclose(z["KMID"], 0.0)


def test_an_unknown_normalization_is_refused(lake):
    with pytest.raises(ValueError, match="normalize"):
        factor_dataset(resolve_factors("KMID"), lake, _window(), normalize="minmax")  # type: ignore[arg-type]


# ---- one preparation for the panel and the dataset ------------------------------------


def test_a_grouped_formula_has_the_panel_values_in_the_dataset():
    """A model trains on the numbers the tear sheet judged, also when the
    formula ranks within a sector."""
    from structlog.testing import capture_logs

    from stonks.factors.engine import panel_from_lake

    names = tuple(f"G{i:02d}.US" for i in range(27))
    days = pd.bdate_range("2024-01-01", periods=60)
    rng = np.random.default_rng(8)
    frames = []
    for name in names:
        c = 20.0 * np.exp(np.cumsum(rng.normal(0, 0.02, len(days))))
        frames.append(
            pd.DataFrame(
                {
                    "ticker": name, "date": days.date, "open": c, "high": c, "low": c,
                    "close": c, "adj_close": c, "volume": 1e6,
                }
            )
        )  # fmt: skip
    with DuckDBLake(":memory:") as db:
        db.migrate()
        db.upsert_prices(pd.concat(frames, ignore_index=True))
        # the third sector has too few names for a group of its own
        db.con.executemany(
            "INSERT INTO instruments (id, asset_class, sector) VALUES (?, 'equity', ?)",
            [
                (n, "Tech" if i < 12 else "Energy" if i < 24 else "Tiny")
                for i, n in enumerate(names)
            ],
        )
        request = PanelRequest(names, days[30].date(), days[-1].date())
        factors = resolve_factors(
            "CSRank($close / Ref($close, 20), sector), CSRank($close / Ref($close, 20)), KMID"
        )
        with capture_logs() as logs:
            data = factor_dataset(factors, db, request, label_horizon=None)
        for factor in factors:
            want = panel_from_lake(factor.node, db, request)
            got = data[factor.id].unstack("ticker").reindex(columns=list(names))
            pd.testing.assert_frame_equal(got, want, check_freq=False, check_names=False)
    assert not data[factors[0].id].equals(data[factors[1].id])
    assert any(e["event"] == "factor.group_fallback" for e in logs)
