"""The ``rose_more`` market question: did one name rise more than another?"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stonks.features.regime_conditions import ConditionContext, build_condition, condition_kinds
from stonks.store.lake import DuckDBLake

DATES = pd.bdate_range("2023-01-02", periods=160)


@pytest.fixture(scope="module")
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    # BND climbs for 80 bars, then falls. BIL climbs slowly all the time.
    bnd = np.concatenate([100 * 1.002 ** np.arange(80), 100 * 1.002**79 * 0.997 ** np.arange(80)])
    for ticker, close in (("BND.US", bnd), ("BIL.US", 100 * 1.0001 ** np.arange(160))):
        db.upsert_prices(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": DATES.date,
                    "open": close,
                    "high": close,
                    "low": close,
                    "close": close,
                    "adj_close": close,
                    "volume": 1e6,
                }
            )
        )
    yield db
    db.close()


def _cond(**fields):
    return build_condition(
        {"kind": "rose_more", "ticker": "BND.US", "than_ticker": "BIL.US", **fields}
    )


def _at(i: int) -> datetime:
    return DATES[i].to_pydatetime()


def test_it_registers_itself():
    assert "rose_more" in condition_kinds()


def test_the_sign_shows_when_the_name_did_not_rise_more(lake):
    ctx = ConditionContext(lake)
    assert _cond(days=60).triggered(_at(79), ctx) is False
    assert _cond(days=60).triggered(_at(159), ctx) is True


def test_a_tie_is_not_a_rise(lake):
    same = _cond(than_ticker="BND.US", days=20)
    assert same.triggered(_at(79), ConditionContext(lake)) is True


def test_too_little_history_or_no_data_is_unknown(lake):
    ctx = ConditionContext(lake)
    assert _cond(days=60).triggered(_at(59), ctx) is None  # 60 closes, one short
    assert _cond(days=60).triggered(_at(60), ctx) is not None
    assert _cond(than_ticker="NONE.US").triggered(_at(159), ctx) is None


def test_it_reads_as_a_clause():
    assert _cond(days=60).calm_words() == "BND.US rose more than BIL.US over 60 days"
