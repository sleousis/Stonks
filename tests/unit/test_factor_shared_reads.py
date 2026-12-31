"""Several factors over one universe read and prepare its bars once, with
the values each factor has on its own."""

from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from stonks.factors import engine as factor_engine
from stonks.factors.bench import factor_bench
from stonks.factors.cache import ParquetPanelCache
from stonks.factors.engine import PanelRequest
from stonks.factors.panels import FactorEngine
from stonks.factors.ranking import RankingFactor, RankingSpec
from stonks.factors.registry import resolve_factors
from stonks.screener.data import ScreenData
from stonks.screener.engine import run_screen
from stonks.screener.spec import ScreenSpec
from stonks.store.lake import DuckDBLake

NAMES = tuple(f"N{i:02d}.US" for i in range(24))
DAYS = pd.bdate_range("2024-01-01", "2025-06-30")
START, END = date(2025, 2, 3), date(2025, 6, 30)
FORMULAS = (
    "KMID, ROC20, MA60, $volume / Ref($volume, 3), "
    "CSRank($close / Ref($close, 10)), CSRank($close / Ref($close, 5), sector)"
)
SETUPS = ("setup_nr7", "setup_inside_bar", "setup_engulfing", "factor:ROC20")


@pytest.fixture(scope="module")
def lake():
    rng = np.random.default_rng(4)
    frames = []
    for i, name in enumerate(NAMES):
        own = DAYS[i * 5 :]  # names list on different days
        close = 40 * np.exp(np.cumsum(rng.normal(0.0002, 0.02, len(own))))
        opens = close * np.exp(rng.normal(0, 0.01, len(own)))
        frames.append(
            pd.DataFrame(
                {
                    "ticker": name,
                    "date": own.date,
                    "open": opens,
                    "high": np.maximum(opens, close) * (1 + rng.random(len(own)) * 0.02),
                    "low": np.minimum(opens, close) * (1 - rng.random(len(own)) * 0.02),
                    "close": close,
                    "adj_close": close * 0.99,
                    "volume": rng.integers(1_000, 90_000, len(own)).astype(float),
                }
            )
        )
    with DuckDBLake(":memory:") as db:
        db.migrate()
        db.upsert_prices(pd.concat(frames, ignore_index=True))
        db.con.executemany(
            "INSERT INTO instruments (id, asset_class, sector) VALUES (?, 'equity', ?)",
            [(n, "Tech" if i % 2 else "Energy") for i, n in enumerate(NAMES)],
        )
        yield db


@pytest.fixture
def reads(monkeypatch):
    """The tickers of each read of bars the factor engine makes."""
    seen: list[tuple[str, ...]] = []
    relation = factor_engine.bars_relation

    def counted(lake, tickers, interval):
        seen.append(tuple(tickers))
        return relation(lake, tickers, interval)

    monkeypatch.setattr(factor_engine, "bars_relation", counted)
    return seen


def _same(got: pd.DataFrame, want: pd.DataFrame) -> None:
    pd.testing.assert_frame_equal(got, want, check_freq=False, check_names=False, rtol=1e-12)
    assert got.notna().any().any()


@pytest.mark.parametrize("sampled", [True, False])
@pytest.mark.parametrize("cached", [True, False])
def test_shared_panels_are_each_factors_own(lake, reads, tmp_path, sampled, cached):
    request = PanelRequest(NAMES, START, END)
    factors = resolve_factors(FORMULAS)
    dates = pd.bdate_range(START, END, freq="7B") if sampled else None
    want = [f.panel(lake, request, dates) for f in factors]
    reads.clear()
    engine = FactorEngine(lake, ParquetPanelCache(tmp_path) if cached else None)
    for got, expected in zip(engine.panels(factors, request, dates), want, strict=True):
        _same(got, expected)
    assert len(reads) == 1
    if cached:
        reads.clear()
        for got, expected in zip(engine.panels(factors, request, dates), want, strict=True):
            _same(got, expected)
        assert reads == []


def test_many_names_and_factors_are_read_in_parts(lake, reads, monkeypatch):
    """A small memory budget splits the factors, never the values."""
    from stonks.factors import panels

    request = PanelRequest(NAMES, START, END)
    factors = resolve_factors(FORMULAS)
    want = [f.panel(lake, request) for f in factors]
    reads.clear()
    monkeypatch.setattr(panels, "BATCH_CELLS", 1)
    for got, expected in zip(FactorEngine(lake).panels(factors, request), want, strict=True):
        _same(got, expected)
    assert len(reads) == len(factors)


def test_the_bench_reads_the_bars_once_for_all_its_factors(lake, reads):
    result = factor_bench(
        resolve_factors(FORMULAS), lake, PanelRequest(NAMES, START, END), horizon=5
    )
    assert [r.factor_id for r in result.rows] == [f.id for f in resolve_factors(FORMULAS)]
    assert all(r.n_dates for r in result.rows)
    assert len(reads) == 2  # the forward returns, then every factor


def _system() -> RankingFactor:
    leaves = [{"factor": f.id, "weight": 1} for f in resolve_factors(FORMULAS)]
    return RankingFactor(RankingSpec.model_validate({"root": {"children": leaves}}))


def test_a_ranking_system_reads_a_day_once(lake, reads):
    system, at = _system(), datetime(2025, 5, 6)
    want = [f.values_at(lake, NAMES, at) for f in system.leaf_factors()]
    reads.clear()
    from stonks.factors.base import factor_values

    got = factor_values(system.leaf_factors(), lake, NAMES, at)
    assert len(got) == len(want)
    for values, own in zip(got, want, strict=True):
        assert values == pytest.approx(own, rel=1e-12, abs=1e-12)
    assert len(reads) == 1
    reads.clear()
    scores, missing = system.scores_at(lake, NAMES, at)
    assert len(reads) == 1
    assert set(scores) == set(NAMES) and set(missing.values()) == {0}


def test_a_screen_reads_the_bars_once_for_its_setups(lake, reads):
    day = date(2025, 5, 6)
    alone = {m: ScreenData(lake, NAMES, day).metric(m) for m in SETUPS}
    reads.clear()
    spec = ScreenSpec.model_validate({"filters": [{"metric": m, "min": -5} for m in SETUPS]})
    result = run_screen(lake, spec, day)
    assert len(reads) == 1
    for row in result.rows:
        for metric in SETUPS:
            assert row.values[metric] == alone[metric].get(row.ticker)
    assert result.rows
