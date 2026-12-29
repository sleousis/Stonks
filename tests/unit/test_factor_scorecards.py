"""Statement factors share one pass over the scorecard, pick statement
versions once per filing, and stop when the job is asked to."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

import stonks.store.pit as pit
from stonks.core.cancel import Cancelled, cancellation
from stonks.factors.bench import factor_bench
from stonks.factors.cache import MemoryPanelCache
from stonks.factors.engine import PanelRequest, membership_frame
from stonks.factors.library.fundamentals import factors
from stonks.factors.panels import FactorEngine
from stonks.factors.ranking import RankGroup, RankingFactor, RankingSpec, RankLeaf
from stonks.factors.registry import get_factor
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.strategies.examples.quality_value import QualityValue
from stonks.strategies.examples.quant_value import QuantValue
from tests.unit.test_quant_value import FISCAL_YEARS, _normal_year, _prices, _write_years

NAMES = tuple(f"T{i:02d}.US" for i in range(10))
DATES = pd.DatetimeIndex(["2024-02-15", "2024-04-15", "2024-05-15", "2024-06-14"])
SHARED = [f for f in factors() if f.id != "quality_value"]


@pytest.fixture
def lake(tmp_path):
    db = DuckDBLake(tmp_path / "lake.duckdb")
    db.migrate()
    for i, name in enumerate(NAMES):
        _prices(db, name, price=8.0 + i)
        years = [_normal_year(5 + i, y, 0.02 * i, 0.0) for y in range(len(FISCAL_YEARS))]
        _write_years(db, name, years, filing_lag=60 + 5 * i)
    yield db
    db.close()


@pytest.fixture
def scored(monkeypatch):
    """How often each strategy scored each name and day."""
    calls: Counter = Counter()
    for cls in (QuantValue, QualityValue):
        original = cls.extract_features

        def counted(self, ticker, as_of, lake, _original=original):
            calls[(type(self).__name__, ticker, as_of)] += 1
            return _original(self, ticker, as_of, lake)

        monkeypatch.setattr(cls, "extract_features", counted)
    return calls


def _request(**kw) -> PanelRequest:
    return PanelRequest(NAMES, date(2024, 2, 1), date(2024, 6, 28), **kw)


def _same(got: pd.DataFrame, want: pd.DataFrame) -> None:
    """Equal, but the engine's index carries no name."""
    pd.testing.assert_frame_equal(got, want, check_names=False)


def test_factors_of_one_strategy_score_each_name_and_day_once(lake, scored):
    engine = FactorEngine(lake)
    panels = {f.id: engine.panel(f, _request(), DATES) for f in factors()}
    assert len(SHARED) == 10
    assert set(scored.values()) == {1}
    assert len(scored) == 2 * len(NAMES) * len(DATES)  # QuantValue and QualityValue
    # the same numbers as each factor on its own, and as one decision at a time
    for f in factors():
        _same(panels[f.id], f.panel(lake, _request(), DATES))
        assert panels[f.id].notna().to_numpy().any(), f.id
        for day in DATES:
            row = panels[f.id].loc[day].dropna().to_dict()
            assert row == f.values_at(lake, NAMES, day.to_pydatetime()), (f.id, day)


def test_the_bench_and_a_ranking_share_the_scorecard_too(lake, scored):
    factor_bench(SHARED[:3], lake, _request(), horizon=5, every_bars=40)
    assert set(scored.values()) == {1}
    scored.clear()
    leaves = [RankLeaf(factor=f.id) for f in SHARED[:3]]
    ranking = RankingFactor(RankingSpec(root=RankGroup(children=leaves)))
    ranking.panel(lake, _request(), DATES)
    assert set(scored.values()) == {1}


def test_a_shared_scorecard_follows_the_data_the_window_and_the_members(lake, scored):
    engine = FactorEngine(lake, MemoryPanelCache())
    first, second = SHARED[0], SHARED[1]
    engine.panel(first, _request(), DATES)
    assert engine.panel(second, _request(), DATES[:2]).shape == (2, len(NAMES))
    only = _request(membership=membership_frame({NAMES[0]: [(date(2024, 1, 1), None)]}))
    assert engine.panel(second, only, DATES).drop(columns=NAMES[0]).isna().to_numpy().all()
    _prices(lake, NAMES[0], price=99.0)
    got = engine.panel(second, _request(), DATES)
    _same(got, second.panel(lake, _request(), DATES))


def test_changing_a_panel_does_not_change_the_next_one(lake):
    engine = FactorEngine(lake)
    f = SHARED[0]
    first = engine.panel(f, _request(), DATES)
    first.iloc[:, :] = 0.0
    _same(engine.panel(f, _request(), DATES), f.panel(lake, _request(), DATES))


def test_a_statement_factor_shares_its_table_with_no_other(lake):
    engine = FactorEngine(lake)
    for f in (get_factor("asset_growth"), get_factor("gross_profitability")):
        _same(engine.panel(f, _request(), DATES), f.panel(lake, _request(), DATES))


def test_a_cancel_stops_a_statement_panel_at_the_next_name(lake, scored):
    checks = iter(range(100))

    def check() -> None:
        if next(checks) >= 3:
            raise Cancelled("stop")

    engine = FactorEngine(lake, MemoryPanelCache())
    with cancellation(check), pytest.raises(Cancelled):
        engine.panel(SHARED[0], _request(), DATES)
    assert sum(scored.values()) == 3
    assert len(engine.cache) == 0


def test_a_panel_computed_while_the_cancel_came_is_not_kept(lake):
    """A read the cancel interrupted can look like missing data."""
    asked = []

    class Slow(type(get_factor("KMID"))):
        def panel(self, lake, request, dates=None):
            out = super().panel(lake, request, dates)
            asked.append(True)
            return out * np.nan

    def check() -> None:
        if asked:
            raise Cancelled("stop")

    engine = FactorEngine(lake, MemoryPanelCache())
    with cancellation(check), pytest.raises(Cancelled):
        engine.panel(Slow("slow", "$close/$open"), _request(), DATES)
    assert len(engine.cache) == 0


# ---- statement versions, picked once per change ----------------------------------------------


def _restated(lake) -> None:
    rows = lake.get_statement_history("income_statement", NAMES[0])
    rows = rows.drop(columns=["available_date"])
    rows["ebit"] = rows["ebit"] * 2.0
    lake.upsert_income_statement(rows, known_at=datetime(2024, 5, 20, 9))


def _read(view) -> dict[str, pd.DataFrame]:
    return {
        "history": view.get_statement_history("income_statement", NAMES[0]),
        "rows": view.get_income_statement(NAMES[0]),
    }


def test_versions_are_picked_once_between_two_changes(lake, monkeypatch):
    lake.con.execute(
        "UPDATE income_statement_versions SET known_at = CAST(filing_date AS TIMESTAMP)"
    )
    _restated(lake)
    calls = []
    original = pit.known_versions
    monkeypatch.setattr(pit, "known_versions", lambda *a, **k: calls.append(1) or original(*a, **k))
    days = pd.bdate_range("2024-01-02", "2024-06-28")
    session = PitSession(lake)
    shared = [_read(session.at(d)) for d in days]
    # two reads, each picked at the start, when the new report is stored,
    # when it counts as filed, and when it is restated
    assert len(calls) == 2 * 4
    for day, got in zip(days, shared, strict=True):
        fresh = _read(PitSession(lake).at(day))
        for name, frame in fresh.items():
            pd.testing.assert_frame_equal(got[name], frame)
    assert shared[-1]["rows"]["ebit"].max() > shared[0]["rows"]["ebit"].max()


def test_a_reader_that_changes_its_rows_does_not_change_the_next_read(lake):
    session, day = PitSession(lake), datetime(2024, 6, 14)
    before = _read(session.at(day))
    for frame in _read(session.at(day)).values():
        frame["ebit"] = -1.0
    for name, frame in _read(session.at(day)).items():
        pd.testing.assert_frame_equal(frame, before[name])
