"""A sector cap at selection that refills from other sectors
(REQ-LEAD-RANK-14, P25)."""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from stonks.factors.selection import select_top_capped
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples.factor_strategy import FactorStrategy, select_top

VALUES = {"A1": 10.0, "A2": 9.0, "A3": 8.0, "B1": 7.0, "B2": 6.0, "C1": 5.0, "X1": 4.0}
SECTORS = {"A1": "Tech", "A2": "Tech", "A3": "Tech", "B1": "Energy", "B2": "Energy", "C1": "Banks"}


def test_without_a_cap_it_is_the_plain_top_slice():
    assert select_top_capped(VALUES, 1, 0.5, SECTORS, None) == select_top(VALUES, 1, 0.5)


def test_a_capped_sector_gives_its_places_to_the_next_best_names():
    held = select_top_capped(VALUES, 1, 4 / 7, SECTORS, 2)
    # four places: A1 and A2, then A3 is over the cap, so B1 and B2 come in
    assert list(held) == ["A1", "A2", "B1", "B2"]
    # each kept name keeps its rank among every scored name
    assert held["B1"] == pytest.approx(select_top(VALUES, 1, 1.0)["B1"])


def test_names_without_a_sector_are_never_capped():
    held = select_top_capped({"X1": 3.0, "X2": 2.0, "X3": 1.0}, 1, 1.0, {}, 1)
    assert set(held) == {"X1", "X2", "X3"}


def test_the_direction_orients_before_the_cap():
    held = select_top_capped(VALUES, -1, 3 / 7, SECTORS, 1)
    assert list(held) == ["X1", "C1", "B2"]


def test_fewer_names_than_places_when_every_sector_is_full():
    held = select_top_capped({"A1": 3.0, "A2": 2.0, "A3": 1.0}, 1, 1.0, SECTORS, 1)
    assert list(held) == ["A1"]


def test_the_cap_must_be_positive():
    with pytest.raises(ValueError, match="max_per_sector"):
        select_top_capped(VALUES, 1, 0.5, SECTORS, 0)


# ---- in the factor strategy ------------------------------------------------------------

DATES = pd.bdate_range("2023-01-02", "2024-03-15")
UNIVERSE = [f"S{i:02d}.US" for i in range(10)]


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    frames = []
    for i, ticker in enumerate(UNIVERSE):
        closes = 100.0 * np.exp(np.linspace(0.0, 0.05 * i, len(DATES)))
        frames.append(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": [d.date() for d in DATES],
                    "open": closes,
                    "high": closes,
                    "low": closes,
                    "close": closes,
                    "adj_close": closes,
                    "volume": 1_000_000,
                }
            )
        )
    db = DuckDBLake(tmp_path_factory.mktemp("cap") / "lake.duckdb")
    db.migrate()
    db.upsert_prices(pd.concat(frames, ignore_index=True))
    # the five best risers are all Tech
    db.upsert_instrument_profile(
        _rows_to_df(
            [
                TickerProfile(id=t, exchange="NYSE", sector="Tech" if i >= 5 else "Other")
                for i, t in enumerate(UNIVERSE)
            ]
        )
    )
    yield db
    db.close()


def test_the_factor_strategy_caps_names_per_sector(lake):
    as_of = datetime(2024, 2, 29)
    params = {"universe": ",".join(UNIVERSE), "factor": "mom_6_1", "top_pct": 0.4}
    plain = FactorStrategy(params)
    capped = FactorStrategy(params | {"max_per_sector": 2})
    held_plain = {t for t in UNIVERSE if plain.estimate_return(t, as_of, lake) is not None}
    held_capped = {t for t in UNIVERSE if capped.estimate_return(t, as_of, lake) is not None}
    assert held_plain == {"S06.US", "S07.US", "S08.US", "S09.US"}
    assert held_capped == {"S08.US", "S09.US", "S03.US", "S04.US"}
