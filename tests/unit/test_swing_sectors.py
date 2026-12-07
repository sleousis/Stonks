"""Sector view of the ``investments_swing`` playbook engine: leaders,
returns, the correlation proxy and the optional gate (design section 4.3;
R-7-2, R-110-2, R-1036-1, R-2254-1, R-2456-1, R-2457-1, R-4125-1,
R-4128-5, R-4717-1)."""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from stonks.strategies.examples._swing_sectors import (
    ETFS,
    OUTSIDE_LABEL,
    sector_evidence,
    sector_gate,
    sector_view,
)
from stonks.strategies.examples._swing_types import SectorView
from tests.unit._swing_lake import AS_OF, DATES, N, frame, lake_factory, trend


@pytest.fixture
def make_lake(tmp_path):
    yield from lake_factory(tmp_path)


def _etfs(rng: np.random.Generator) -> dict[str, np.ndarray]:
    """Each ETF a noisy walk; the last week ranks XLK, XLE, XLV first."""
    out = {}
    for i, etf in enumerate(ETFS):
        steps = rng.normal(0.0003, 0.01, N)
        boost = {"XLK.US": 0.02, "XLE.US": 0.015, "XLV.US": 0.01}.get(etf, -0.002 * (i % 3))
        steps[-5:] = boost
        out[etf] = 100 * np.exp(np.cumsum(steps))
    return out


def test_leaders_are_the_top_three_by_five_session_return(make_lake):
    rng = np.random.default_rng(0)
    lake = make_lake({"SPY.US": trend(0.0005), **_etfs(rng)})
    view = sector_view(lake, [], AS_OF, {})
    assert view.leaders == ("XLK.US", "XLE.US", "XLV.US")
    row = view.etf_returns["XLK.US"]
    assert {"d5", "d20", "rel20", "x1m", "x3m", "x52w", "persistence"} <= set(row)
    assert 0 <= row["persistence"] <= 4
    assert view.stale is False


def test_correlation_proxy_maps_unlabelled_names(make_lake):
    rng = np.random.default_rng(1)
    etfs = _etfs(rng)
    xle = etfs["XLE.US"]
    oil = xle * np.exp(rng.normal(0, 0.002, N))  # moves with energy
    lake = make_lake({"SPY.US": trend(0.0005), **etfs, "OIL.US": oil})
    view = sector_view(lake, ["OIL.US"], AS_OF, {})
    assert view.ticker_etf["OIL.US"] == "XLE.US"
    assert "OIL.US" in view.proxied
    ev = sector_evidence(view, "OIL.US")
    assert ev["proxy"] is True and ev["in_leaders"] is True
    # classic: labels only
    assert (
        "OIL.US" not in sector_view(lake, ["OIL.US"], AS_OF, {"sector_source": "labels"}).ticker_etf
    )


def test_label_beats_the_proxy(make_lake):
    rng = np.random.default_rng(2)
    etfs = _etfs(rng)
    lake = make_lake({"SPY.US": trend(0.0005), **etfs, "OIL.US": etfs["XLE.US"] * 1.0})
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "OIL.US", "asset_class": "equity", "sector": "Utilities"}]),
        known_at=datetime(2024, 1, 1),
    )
    view = sector_view(lake, ["OIL.US"], AS_OF, {})
    assert view.ticker_etf["OIL.US"] == "XLU.US"
    assert "OIL.US" not in view.proxied
    assert sector_evidence(view, "OIL.US")["label"] == OUTSIDE_LABEL


def test_uncorrelated_names_stay_unmapped(make_lake):
    rng = np.random.default_rng(3)
    lake = make_lake(
        {
            "SPY.US": trend(0.0005),
            **_etfs(rng),
            "ODD.US": 100 * np.exp(np.cumsum(np.random.default_rng(99).normal(0, 0.02, N))),
        }
    )
    view = sector_view(lake, ["ODD.US"], AS_OF, {})
    assert "ODD.US" not in view.ticker_etf
    assert sector_evidence(view, "ODD.US")["label"] == "unavailable"


def test_stale_etfs_carry_the_last_ranking(make_lake):
    rng = np.random.default_rng(4)
    lake = make_lake({"SPY.US": trend(0.0005)})
    etfs = _etfs(rng)
    lake.upsert_prices(
        pd.concat([frame(t, c[:-2], DATES[:-2]) for t, c in etfs.items()], ignore_index=True)
    )
    view = sector_view(lake, [], AS_OF, {})
    assert view.stale is True
    assert len(view.leaders) == 3


def test_sector_gate_is_an_option_with_exemptions():
    view = SectorView(
        leaders=("XLK.US", "XLE.US", "XLV.US"),
        ticker_etf={"A.US": "XLK.US", "B.US": "XLU.US"},
        proxied=frozenset(),
        etf_returns={},
    )
    assert sector_gate(view, "B.US", {}) is True  # rank mode never blocks (R-7-2)
    gate = {"sector_mode": "gate"}
    assert sector_gate(view, "A.US", gate) is True
    assert sector_gate(view, "B.US", gate) is False
    assert sector_gate(view, "B.US", {**gate, "sector_gate_exempt": "B.US"}) is True
    assert sector_gate(view, "C.US", gate) is True  # unmapped: missing data passes


def test_empty_lake_gives_an_empty_view(make_lake):
    view = sector_view(make_lake({}), ["A.US"], AS_OF, {})
    assert view.leaders == () and view.ticker_etf == {}
    assert sector_view(object(), ["A.US"], AS_OF, {}).leaders == ()


def test_no_bar_after_the_decision_is_used(make_lake):
    rng = np.random.default_rng(5)
    etfs = _etfs(rng)
    full = make_lake({"SPY.US": trend(0.0005), **etfs})
    cut = N - 20
    short = make_lake({})
    series = {"SPY.US": trend(0.0005), **etfs}
    short.upsert_prices(
        pd.concat([frame(t, c[:cut], DATES[:cut]) for t, c in series.items()], ignore_index=True)
    )
    day = DATES[cut - 1].date()
    a, b = sector_view(full, [], day, {}), sector_view(short, [], day, {})
    assert a.leaders == b.leaders
    assert a.etf_returns == b.etf_returns
