"""The authentic Minervini assessment of the ``investments_swing``
playbook engine (design section 4.3; R-2157-1, R-2117-1, R-2153-1,
R-4655-1)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from stonks.features.swing import trend_template
from stonks.strategies.examples._swing_minervini import CONDITIONS, minervini_assess
from stonks.strategies.examples._swing_types import Bars


def _bars(close: np.ndarray) -> Bars:
    c = np.asarray(close, dtype=float)
    return Bars(
        stamps=np.arange(len(c)).astype("datetime64[D]").astype("datetime64[ns]"),
        open=c,
        high=c * 1.01,
        low=c * 0.99,
        close=c,
        volume=np.full(len(c), 1e6),
    )


def test_uptrend_passes_all_eight_and_the_template():
    close = 50 * np.exp(0.003 * np.arange(300))
    got = minervini_assess(_bars(close), 85.0, {})
    assert all(got[k].state == "pass" for k in CONDITIONS)
    assert got["template"].state == "pass"
    assert got["template"].value == "2017"


def test_missing_rs_rank_is_unavailable_never_passed():
    close = 50 * np.exp(0.003 * np.arange(300))
    got = minervini_assess(_bars(close), None, {})
    assert got["rs_rank"].state == "unavailable"
    assert got["template"].state == "unavailable"


def test_short_history_is_unavailable_and_a_failure_fails():
    got = minervini_assess(_bars(np.full(60, 10.0)), 90.0, {})
    assert got["sma150_above_sma200"].state == "unavailable"
    falling = 100 * np.exp(-0.003 * np.arange(300))
    assert minervini_assess(_bars(falling), 90.0, {})["template"].state == "fail"


def test_matches_the_classic_trend_template():
    rng = np.random.default_rng(0)
    close = 100 * np.exp(np.cumsum(rng.normal(0.001, 0.02, 320)))
    b = _bars(close)
    got = minervini_assess(b, 72.0, {})
    want = trend_template(pd.Series(b.close), pd.Series(b.high), pd.Series(b.low), 72.0)
    for k in CONDITIONS:
        v = want.checks[k]
        assert got[k].state == ("unavailable" if v is None else "pass" if v else "fail")


def test_2013_edition_needs_30_percent_over_the_low():
    # 27% over the 52 week low: passes 2017 (25%), fails 2013 (30%)
    close = np.concatenate([np.full(100, 100.0), np.linspace(100.0, 127.0 / 0.99, 200)])
    close[-1] = 127.0
    b = _bars(close)
    assert minervini_assess(b, 90.0, {})["above_52w_low"].state == "pass"
    assert minervini_assess(b, 90.0, {"minervini_edition": "2013"})["above_52w_low"].state == "fail"


def test_composite_is_report_only():
    close = 50 * np.exp(0.003 * np.arange(300))
    comp = minervini_assess(_bars(close), 85.0, {})["composite"]
    assert comp.state == "n/a" and comp.note == "report only"
    assert sorted(comp.value) == list(range(1, 21))
    assert comp.value[18] == "pass"
    assert comp.value[12] == "unavailable" and comp.value[10] == "n/a"
