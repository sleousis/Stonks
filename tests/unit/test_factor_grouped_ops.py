"""Grouped and masked cross-section operators (REQ-LEAD-RANK-3).

``CSRank``, ``CSZScore``, ``CSDemean`` and ``CSWinsorize`` work on each
date's members, over the whole universe or within a ``sector`` or ``size``
group. A group with fewer than 10 names uses the whole universe and is
flagged. ``Mask(x, cond)`` empties a cell, and an empty cell is left out of
every cross-section. Values are checked against pandas by hand (P12: the
sector is the one known on each day)."""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from stonks.factors.base import ExpressionFactor
from stonks.factors.engine import (
    MIN_GROUP_NAMES,
    SIZE_GROUPS,
    SIZE_WINDOW,
    evaluate,
    group_fallbacks,
    prepare_bars,
)
from stonks.factors.expression import (
    ExpressionError,
    groups_of,
    lookback,
    operators,
    parse,
    parse_factor,
)
from stonks.factors.groups import sector_labels

DATES = pd.bdate_range("2024-01-01", periods=4)
RNG = np.random.default_rng(7)

# 12 names in Tech, 12 in Energy, 3 in Utilities (under 10: falls back)
SECTORS = {f"T{i:02d}": "Tech" for i in range(12)}
SECTORS |= {f"E{i:02d}": "Energy" for i in range(12)}
SECTORS |= {f"U{i:02d}": "Utilities" for i in range(3)}
TICKERS = list(SECTORS)


def _bars(closes: dict[str, np.ndarray], volumes: dict[str, np.ndarray] | None = None):
    rows = []
    for ticker, values in closes.items():
        vols = (volumes or {}).get(ticker, np.full(len(values), 100.0))
        for d, c, v in zip(
            pd.bdate_range("2024-01-01", periods=len(values)), values, vols, strict=True
        ):
            rows.append(
                {
                    "ticker": ticker,
                    "timestamp": d,
                    "open": c,
                    "high": c,
                    "low": c,
                    "close": c,
                    "adj_close": c,
                    "volume": v,
                }
            )
    return pd.DataFrame(rows)


CLOSES = {t: RNG.uniform(10, 100, len(DATES)) for t in TICKERS}
RAW = _bars(CLOSES)
SECTOR_PANEL = pd.DataFrame({t: [SECTORS[t]] * len(DATES) for t in TICKERS}, index=DATES)


def _panel(text: str, raw: pd.DataFrame = RAW, sectors: pd.DataFrame | None = SECTOR_PANEL):
    tickers = list(dict.fromkeys(raw["ticker"]))
    return evaluate(parse_factor(text), prepare_bars(raw, sectors=sectors), tickers)


def _closes() -> pd.DataFrame:
    return pd.DataFrame(CLOSES, index=DATES)


def _by_sector(frame: pd.DataFrame, fn) -> pd.DataFrame:
    """``fn`` applied to each date's row within each sector of 10 or more
    names, and over the whole row for the rest."""
    out = frame.copy() * np.nan
    labels = pd.Series(SECTORS)
    sizes = labels.value_counts()
    for day, row in frame.iterrows():
        whole = fn(row)
        for sector, names in labels.groupby(labels).groups.items():
            names = list(names)
            if sizes[sector] >= MIN_GROUP_NAMES:
                out.loc[day, names] = fn(row[names]).to_numpy()
            else:
                out.loc[day, names] = whole[names].to_numpy()
    return out


def _rank(row: pd.Series) -> pd.Series:
    return row.rank(pct=True)


def _zscore(row: pd.Series) -> pd.Series:
    return (row - row.mean()) / row.std(ddof=0)


def _demean(row: pd.Series) -> pd.Series:
    return row - row.mean()


# ---- parsing --------------------------------------------------------------------------


def test_a_group_is_a_bare_name_and_survives_the_canonical_form():
    node = parse("CSRank($close / Ref($close, 1), sector)")
    assert str(node) == "CSRank(Div($close,Ref($close,1)),sector)"
    assert parse(str(node)) == node
    assert groups_of(node) == {"sector"}
    assert groups_of(parse("CSZScore($close, size) + CSRank($close)")) == {"size"}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("CSRank($close, industry)", "unknown group"),
        ("Mean($close, sector)", "whole number"),
        ("CSRank($close, sector, size)", "arguments"),
        ("CSWinsorize($close, 0.9, 0.1)", "lower"),
        ("CSWinsorize($close, 0, 0.9)", "between 0 and 1"),
        ("sector", "unknown name"),
    ],
)
def test_bad_groups_and_bounds_are_refused(text, message):
    with pytest.raises(ExpressionError, match=message):
        parse(text)


def test_demean_and_winsorize_of_a_price_level_are_refused():
    # each name's level is in its own adjusted units, so the mean of levels
    # would change with later splits
    with pytest.raises(ExpressionError, match="ratio"):
        parse_factor("CSDemean($close)")
    with pytest.raises(ExpressionError, match="ratio"):
        parse_factor("CSWinsorize(Mean($close, 5), 0.05, 0.95)")
    parse_factor("CSDemean($close / Ref($close, 1))")
    parse_factor("CSZScore($close)")  # a z-score has no units


def test_a_size_group_needs_the_dollar_volume_window_as_warmup():
    assert lookback(parse("CSRank($close, size)")) == SIZE_WINDOW - 1
    assert lookback(parse("CSRank(Mean($close, 50), size)")) == 49


def test_the_operator_list_names_the_new_operators():
    names = {op["name"]: op for op in operators()}
    for name in ("CSZScore", "CSDemean", "CSWinsorize", "Mask"):
        assert name in names
    assert names["CSRank"]["signature"] == "CSRank(x, [group])"
    assert names["CSWinsorize"]["signature"] == "CSWinsorize(x, lo, hi, [group])"


def test_an_expression_factor_with_sectors_fingerprints_the_sector_versions():
    assert ExpressionFactor("f", "CSRank($close, sector)").tables == ("instrument_sector_versions",)
    assert ExpressionFactor("g", "CSRank($close, size)").tables == ()


# ---- values ---------------------------------------------------------------------------


def test_whole_universe_operators_match_pandas():
    closes = _closes()
    np.testing.assert_allclose(_panel("CSZScore($close)")[TICKERS], closes.apply(_zscore, axis=1))
    returns = closes / closes.shift(1)
    got = _panel("CSDemean($close / Ref($close, 1))")[TICKERS]
    np.testing.assert_allclose(got.iloc[1:], returns.apply(_demean, axis=1).iloc[1:])
    assert got.iloc[0].isna().all()


def test_winsorize_clips_to_the_cross_section_quantiles():
    ratio = _closes() / _closes().shift(1)
    got = _panel("CSWinsorize($close / Ref($close, 1), 0.1, 0.9)")[TICKERS]
    for day in DATES[1:]:
        row = ratio.loc[day]
        want = row.clip(row.quantile(0.1), row.quantile(0.9))
        np.testing.assert_allclose(got.loc[day], want)


@pytest.mark.parametrize(
    ("op", "fn"),
    [("CSRank", _rank), ("CSZScore", _zscore)],
)
def test_sector_groups_match_pandas_and_small_groups_use_the_universe(op, fn):
    got = _panel(f"{op}($close, sector)")[TICKERS]
    want = _by_sector(_closes(), fn)
    np.testing.assert_allclose(got, want[TICKERS])
    whole = _closes().apply(fn, axis=1)
    tech = [t for t in TICKERS if t.startswith("T")]
    assert not np.allclose(got[tech], whole[tech])  # the group really mattered


def test_demean_by_sector():
    ratio = _closes() / _closes().shift(1)
    got = _panel("CSDemean($close / Ref($close, 1), sector)")[TICKERS]
    want = _by_sector(ratio, _demean)
    np.testing.assert_allclose(got.iloc[1:], want.iloc[1:][TICKERS])


def test_a_small_group_is_flagged_and_the_rest_are_not():
    prepared = prepare_bars(RAW, sectors=SECTOR_PANEL)
    flags = group_fallbacks(parse_factor("CSRank($close, sector)"), prepared, TICKERS)
    assert flags[[t for t in TICKERS if t.startswith("U")]].all().all()
    assert not flags[[t for t in TICKERS if not t.startswith("U")]].any().any()
    # no group, no fallback
    plain = group_fallbacks(parse_factor("CSRank($close)"), prepared, TICKERS)
    assert not plain.any().any()


def test_a_name_without_a_sector_uses_the_whole_universe():
    sectors = SECTOR_PANEL.copy()
    sectors["T00"] = None
    got = _panel("CSRank($close, sector)", sectors=sectors)
    whole = _closes().apply(_rank, axis=1)
    np.testing.assert_allclose(got["T00"], whole["T00"])
    flags = group_fallbacks(
        parse_factor("CSRank($close, sector)"), prepare_bars(RAW, sectors=sectors), TICKERS
    )
    assert flags["T00"].all()


def test_without_sector_labels_every_name_falls_back():
    got = _panel("CSRank($close, sector)", sectors=None)
    np.testing.assert_allclose(got[TICKERS], _closes().apply(_rank, axis=1))


def test_mask_drops_cells_from_the_statistics():
    volumes = {t: np.full(len(DATES), 1.0 if t.startswith("T") else 0.0) for t in TICKERS}
    raw = _bars(CLOSES, volumes)
    got = _panel("CSZScore(Mask($close, $volume))", raw)
    tech = [t for t in TICKERS if t.startswith("T")]
    # a masked cell is empty and is left out of the mean and the spread
    assert got.drop(columns=tech).isna().all().all()
    np.testing.assert_allclose(got[tech], _closes()[tech].apply(_zscore, axis=1))


def test_size_groups_split_by_trailing_dollar_volume():
    n_days = SIZE_WINDOW + 3
    names = [f"S{i:02d}" for i in range(30)]
    closes = {t: RNG.uniform(10, 100, n_days) for t in names}
    # dollar volume rises with the name's number, so the groups are names
    # 0-9 (small), 10-19 (mid) and 20-29 (large)
    volumes = {t: np.full(n_days, 1_000.0 * (i + 1)) / closes[t] for i, t in enumerate(names)}
    raw = _bars(closes, volumes)
    got = evaluate(parse_factor("CSRank($close, size)"), prepare_bars(raw), names)
    frame = pd.DataFrame(closes, index=got.index)
    assert got.iloc[: SIZE_WINDOW - 1].notna().all().all()  # warm-up falls back
    for day in got.index[SIZE_WINDOW - 1 :]:
        for k in range(SIZE_GROUPS):
            group = names[k * 10 : (k + 1) * 10]
            np.testing.assert_allclose(got.loc[day, group], frame.loc[day, group].rank(pct=True))
    flags = group_fallbacks(parse_factor("CSRank($close, size)"), prepare_bars(raw), names)
    assert flags.iloc[: SIZE_WINDOW - 1].all().all()
    assert not flags.iloc[SIZE_WINDOW - 1 :].any().any()


# ---- point in time --------------------------------------------------------------------


class _Lake:
    """Sector versions of two names: X moves from Energy to Tech on day 3."""

    def __init__(self, versions: pd.DataFrame) -> None:
        self.versions = versions

    def instrument_sector_versions(self, tickers):
        return self.versions[self.versions["id"].isin(tickers)].reset_index(drop=True)

    def instrument_sectors(self, tickers):
        return pd.DataFrame({"id": [], "sector": [], "gic_sector": []})


def test_the_sector_of_each_day_is_the_one_known_then():
    versions = pd.DataFrame(
        {
            "id": ["X", "X"],
            "sector": ["Energy", "Tech"],
            "gic_sector": [None, None],
            "known_at": [datetime(2023, 1, 1), datetime(2024, 1, 3, 15)],
        }
    )
    labels = sector_labels(_Lake(versions), ["X"], DATES)
    assert list(labels["X"]) == ["Energy", "Energy", "Tech", "Tech"]


def test_the_point_in_time_view_hides_later_sector_versions(tmp_path):
    from stonks.store.lake import DuckDBLake
    from stonks.store.pit import PointInTimeLake

    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        lake.con.execute(
            "INSERT INTO instrument_sector_versions (ticker, sector, known_at) VALUES "
            "('X', 'Energy', TIMESTAMP '2024-06-01'), ('X', 'Tech', TIMESTAMP '2024-09-01'), "
            "('Y', 'Tech', TIMESTAMP '2024-08-01')"
        )
        view = PointInTimeLake(lake, datetime(2024, 7, 1))
        seen = view.instrument_sector_versions(["X", "Y"])
        # the first version of each name counts from the start (migration 022)
        assert sorted(zip(seen["id"], seen["sector"], strict=True)) == [
            ("X", "Energy"),
            ("Y", "Tech"),
        ]
        later = PointInTimeLake(lake, datetime(2024, 10, 1)).instrument_sector_versions(["X"])
        assert list(later["sector"]) == ["Energy", "Tech"]


# ---- point in time within the day (P12) -----------------------------------------------

#: X moves from Energy to Tech at 15:00 on 2024-01-03.
_MOVE = pd.DataFrame(
    {
        "id": ["X", "X"],
        "sector": ["Energy", "Tech"],
        "gic_sector": [None, None],
        "known_at": [datetime(2023, 1, 1), datetime(2024, 1, 3, 15)],
    }
)
_HOURS = pd.DatetimeIndex(["2024-01-03 10:00", "2024-01-03 14:00", "2024-01-03 16:00"])


def test_an_hourly_decision_sees_only_versions_out_by_its_close():
    """A bar is decided at its close (``decision_reach``): the 10:00 and
    14:00 bars close before the 15:00 version, the 16:00 bar after it."""
    from stonks.core.interval import Interval

    labels = sector_labels(_Lake(_MOVE), ["X"], _HOURS, decision_interval=Interval.HOUR_1)
    assert list(labels.index) == list(_HOURS)
    assert list(labels["X"]) == ["Energy", "Tech", "Tech"]


def test_a_decision_at_a_time_of_day_sees_only_versions_out_by_then():
    labels = sector_labels(_Lake(_MOVE), ["X"], _HOURS)
    assert list(labels["X"]) == ["Energy", "Energy", "Tech"]


def test_a_daily_decision_sees_the_versions_of_its_whole_day():
    """The one rule of ``stonks.core.interval``: a daily decision closes at
    the end of its day, as the point-in-time view shows it."""
    days = pd.DatetimeIndex(["2024-01-02", "2024-01-03"])
    late = _MOVE.assign(known_at=[datetime(2023, 1, 1), datetime(2024, 1, 3, 23, 59)])
    assert list(sector_labels(_Lake(late), ["X"], days)["X"]) == ["Energy", "Tech"]
    midnight = _MOVE.assign(known_at=[datetime(2023, 1, 1), datetime(2024, 1, 4)])
    # seen at the very end of the 3rd: the point-in-time view of the 3rd shows it too
    assert list(sector_labels(_Lake(midnight), ["X"], days)["X"]) == ["Energy", "Tech"]


def test_intraday_rows_take_the_label_known_at_their_own_bar():
    """``prepare_bars`` matches each bar to its own stamp, not to the last
    label of its day."""
    from stonks.core.interval import Interval

    raw = pd.DataFrame(
        [
            {
                "ticker": "X",
                "timestamp": s,
                "open": 1.0,
                "high": 1.0,
                "low": 1.0,
                "close": 1.0,
                "adj_close": 1.0,
                "volume": 1.0,
            }
            for s in _HOURS
        ]
    )
    labels = sector_labels(_Lake(_MOVE), ["X"], _HOURS, decision_interval=Interval.HOUR_1)
    prepared = prepare_bars(raw, sectors=labels)
    assert list(prepared["grp_sector"]) == ["Energy", "Tech", "Tech"]


def test_hourly_labels_match_the_point_in_time_view(tmp_path):
    """Each hourly decision reads the same label from the whole lake as from
    a point-in-time view at that bar."""
    from stonks.core.interval import Interval
    from stonks.store.lake import DuckDBLake
    from stonks.store.pit import PointInTimeLake

    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        lake.con.execute(
            "INSERT INTO instrument_sector_versions (ticker, sector, known_at) VALUES "
            "('X', 'Energy', TIMESTAMP '2023-01-01'), ('X', 'Tech', TIMESTAMP '2024-01-03 15:00')"
        )
        whole = sector_labels(lake, ["X"], _HOURS, decision_interval=Interval.HOUR_1)
        for stamp in _HOURS:
            view = PointInTimeLake(lake, stamp, decision_interval=Interval.HOUR_1)
            cut = sector_labels(
                view, ["X"], pd.DatetimeIndex([stamp]), decision_interval=Interval.HOUR_1
            )
            assert cut.loc[stamp, "X"] == whole.loc[stamp, "X"]
